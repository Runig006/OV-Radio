import logging
import shutil
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from ov_radio.config import get_settings
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.song import FileStatus, SongOrigin
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.pipelines.download_flow import DownloadFlow
from ov_radio.modules.pipelines.song_download_flow import SongDownloadFlow
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.account_service import AccountService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.work_user import find_work_user_id
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

logger = logging.getLogger(__name__)

# Playlists read per page when seeding
SEED_PAGE_SIZE = 100


class DownloadWorker(BasicPipelineWorker):
    # Downloads to the database: the source syncs, the single downloads and the packs of songs run side by side
    WORK_TYPES = (WorkType.SYNC_SOURCE, WorkType.DOWNLOAD, WorkType.SONG_DOWNLOAD)
    NAME = "download"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"
    PARALLEL_KEY = "downloads.parallel_works"
    PAUSED_KEY = "downloads.is_paused"

    async def register_download_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("downloads.max_attempts", "int", 5, {"min": 1})
        await setting_service.register("downloads.pack_size", "int", 50, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 3, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def pause_worker(self) -> None:
        # The songs the stopped works left downloading are orphans: they fail, and the module downloads them on resume
        await super().pause_worker()
        await self.clean_downloading_songs(skip_active=True)
        get_ws_hub().publish_change("works", [], [])

    async def run_work(self, work_id: int) -> None:
        # Whatever ends the work, one that was testing a blocked module included, the works that wait for the block get
        # their run_at again
        try:
            await super().run_work(work_id)
        finally:
            await self.release_blocked_works()

    async def list_module_blocks(self) -> list[dict[str, Any]]:
        # Each block says whose account it is: the name of the user, or null for the account of the server and for the
        # calls without account
        list_blocks = get_module_registry().blocks.list_blocks()
        account_ids = []
        for block in list_blocks:
            if block.account_id is not None:
                account_ids.append(block.account_id)
        async with session_factory() as session:
            owner_names = await AccountService(session).find_owner_names(account_ids)
        blocks = []
        for block in list_blocks:
            item = {
                "module": block.module_name,
                "account_id": block.account_id,
                "account_owner": owner_names.get(block.account_id),
                "error": block.error,
                "blocked_until": block.blocked_until.isoformat(),
                "is_probing": block.probe_work_id is not None,
                "waiting_work_ids": sorted(block.waiting_work_ids),
            }
            blocks.append(item)
        return blocks

    def build_download_cache_root(self) -> Path:
        return Path(get_settings().work_dir) / "downloads"

    # region Cleaning and seeding

    async def clean_downloading_songs(self, skip_active: bool) -> int:
        # Songs left DOWNLOADING with no flow running are orphans and fail, so their module downloads them again; while
        # flows run they may be theirs, so skip_active leaves them alone
        if skip_active and self.running_tasks:
            return 0
        failed_count = await self.fail_downloading_songs("Download interrupted")

        # The cache of a flow that is running is not touched
        cache_root = self.build_download_cache_root()
        if not skip_active and cache_root.exists():
            shutil.rmtree(cache_root)
        return failed_count

    async def fail_downloading_songs(self, error: str) -> int:
        # The songs asked for again and not started are orphans too. One that still has a file is a download again cut
        # short: it keeps its old file and goes back to the catalog, ALTERED so it is placed again; the others fail. The
        # answer is how many failed
        async with session_factory() as session:
            song_service = SongService(session)
            song_ids = await song_service.find_song_ids_by_file_status(FileStatus.DOWNLOADING)
            requested_ids = await song_service.find_song_ids_by_file_status(FileStatus.REQUESTED)
            song_ids.extend(requested_ids)
            items = []
            failed_ids = []
            for song in await song_service.find_by_ids(song_ids):
                file_status = FileStatus.ALTERED
                if song.file is None:
                    file_status = FileStatus.FAILED
                    failed_ids.append(song.id)
                item = {
                    "id": song.id,
                    "file_status": file_status,
                }
                items.append(item)
            await song_service.save(items)
        if failed_ids:
            logger.error(f"Songs {failed_ids} failed: {error}")
        return len(failed_ids)

    async def seed_source_works(self) -> None:
        # Every playlist source gets the sync work its schedule asks for
        async with session_factory() as session:
            playlist_service = PlaylistService(session)
            work_service = WorkService(session)

            list_filter = {
                "sort": "id",
            }
            cursor = None
            while True:
                page = {
                    "cursor": cursor,
                    "limit": SEED_PAGE_SIZE,
                }
                result = await playlist_service.list_models(list_filter, page)
                for playlist in result["items"]:
                    await self.seed_playlist_works(work_service, playlist.id, playlist.sources)
                cursor = result["next_cursor"]
                if cursor is None:
                    break

    async def seed_saved_playlists(self, playlists: list[dict[str, Any]]) -> None:
        # The playlists as the save gave them back: their sources get the work their schedule asks for
        async with session_factory() as session:
            work_service = WorkService(session)
            for playlist in playlists:
                await self.seed_playlist_works(work_service, playlist["id"], playlist["sources"])
        self.wake_worker()

    async def seed_playlist_works(self, work_service: WorkService, playlist_id: int,
                                  sources: list[dict[str, Any]] | None) -> None:
        items = []
        for source in sources or []:
            run_at = self.find_source_run_at(source)
            existing_work = await work_service.find_source_work(playlist_id, source["id"])
            if existing_work is None:
                if run_at is not None:
                    item = {
                        "type": WorkType.SYNC_SOURCE,
                        "user_id": await find_work_user_id(work_service.session, source.get("user_id")),
                        "playlist_id": playlist_id,
                        "source_id": source["id"],
                        "payload": {},
                        "run_at": run_at,
                    }
                    items.append(item)
                continue
            if not self.is_next_scheduled_work(existing_work):
                continue
            if run_at is None:
                await work_service.delete([existing_work.id])
                continue
            if run_at != existing_work.run_at:
                item = {
                    "id": existing_work.id,
                    "run_at": run_at,
                }
                items.append(item)
        await work_service.save(items)

    def find_source_run_at(self, source: dict[str, Any]) -> datetime | None:
        # When the sync work of a source is due; None when nothing is scheduled. A source never attempted syncs now,
        # manual or not. A manual one is synced only when asked. With an interval, the next sync is due an interval
        # after the last attempt, good or failed
        if source.get("attempted_at") is None:
            return utc_now()
        interval_hours = source.get("sync_interval_hours")
        if interval_hours is None:
            return None
        return datetime.fromisoformat(source["attempted_at"]) + timedelta(hours=interval_hours)

    def is_next_scheduled_work(self, work: Work) -> bool:
        # Only the next scheduled sync is moved or deleted: a running work, one retrying after a failure, a parked one
        # and one asked for now are left alone
        if work.id in self.running_tasks:
            return False
        if work.attempts != 0:
            return False
        return utc_now() < work.run_at < PARKED_RUN_AT

    # endregion

    # region Queueing

    async def queue_songs(self, song_ids: list[int], user_id: int | None) -> list[int]:
        # The one way to ask for the download of songs: every call makes its own works, one per stretch of the pack size, for
        # the user that asked for the songs. A song that is in a work of songs waiting or running is left out, also when it
        # is inside another pack. Answers the ids queued
        if not song_ids:
            return []

        async with session_factory() as session:
            pack_size = await SettingService(session).get_value("downloads.pack_size")
            work_user_id = await find_work_user_id(session, user_id)
            work_service = WorkService(session)
            known_ids = await work_service.find_song_ids_of_type(WorkType.SONG_DOWNLOAD)
            queued_ids = []
            for song_id in song_ids:
                if song_id not in known_ids:
                    known_ids.add(song_id)
                    queued_ids.append(song_id)
            items = []
            for start in range(0, len(queued_ids), pack_size):
                item = {
                    "type": WorkType.SONG_DOWNLOAD,
                    "user_id": work_user_id,
                    "payload": {
                        "song_ids": queued_ids[start:start + pack_size],
                    },
                    "run_at": utc_now(),
                }
                items.append(item)
            if items:
                await work_service.save(items)
        if queued_ids:
            self.wake_worker()
        return queued_ids

    # endregion

    # region Running a work

    async def run_due_work(self, work: Work) -> None:
        if work.type == WorkType.SYNC_SOURCE:
            await self.run_sync_source_work(work)
        elif work.type == WorkType.SONG_DOWNLOAD:
            await self.run_song_download_work(work)
        else:
            await self.run_download_work(work)

    async def run_sync_source_work(self, work: Work) -> None:
        entry = await self.find_source_entry(work)
        if entry is None:
            await self.delete_work(work.id)
            return

        await self.run_download_flow(work, entry, SongOrigin.PLAYLIST_SYNC, None)
        await self.reschedule_source_work(work, None)

    async def run_download_work(self, work: Work) -> None:
        source = {
            "type": work.payload["type"],
            "ref": work.payload["ref"],
            "options": {},
        }
        hint = None
        if work.payload.get("hint") is not None:
            hint = SongHint.from_payload(work.payload["hint"])
        await self.run_download_flow(work, source, SongOrigin.SINGLE_DOWNLOAD, hint)
        await self.delete_work(work.id)

    async def run_song_download_work(self, work: Work) -> None:
        pack_size = await self.read_setting("downloads.pack_size")
        song_download_flow = SongDownloadFlow(session_factory, get_module_registry(), self.build_download_cache_root(),
                                              pack_size)
        await song_download_flow.download_songs(work)
        await self.delete_work(work.id)

    async def run_download_flow(self, work: Work, source: dict[str, Any], origin: int, hint: SongHint | None) -> None:
        pack_size = await self.read_setting("downloads.pack_size")
        download_flow = DownloadFlow(session_factory, get_module_registry(), self.build_download_cache_root(), pack_size)
        await download_flow.download_source(work, source, origin, hint)

    async def find_source_entry(self, work: Work) -> dict[str, Any] | None:
        # The source of a SYNC_SOURCE work inside its playlist; None when the playlist or the source is gone
        async with session_factory() as session:
            playlists = await PlaylistService(session).find_by_ids([work.playlist_id])
        if not playlists:
            return None
        for entry in playlists[0].sources or []:
            if entry["id"] == work.source_id:
                return entry
        return None

    # endregion

    # region Scheduling

    async def reschedule_source_work(self, work: Work, last_error: str | None) -> None:
        # A source with an interval goes back to its schedule, keeping the error when it has one; a manual one has no
        # next sync, so its work goes
        entry = await self.find_source_entry(work)
        if entry is None or entry.get("sync_interval_hours") is None:
            await self.delete_work(work.id)
            return

        item = {
            "id": work.id,
            "attempts": 0,
            "last_error": last_error,
            "run_at": utc_now() + timedelta(hours=entry["sync_interval_hours"]),
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

    async def give_up_work(self, work: Work, error_text: str, attempts: int) -> None:
        # Out of attempts: a sync goes back to its schedule, a single download is dropped
        if work.type == WorkType.SYNC_SOURCE:
            await self.reschedule_source_work(work, error_text)
            return
        await super().give_up_work(work, error_text, attempts)

    # endregion


@lru_cache
def get_download_worker() -> DownloadWorker:
    return DownloadWorker()
