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
from ov_radio.modules.pipelines.redownload_flow import RedownloadFlow
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

logger = logging.getLogger(__name__)

# Playlists read per page when seeding
SEED_PAGE_SIZE = 100


class DownloadWorker(BasicPipelineWorker):
    # Downloads to the database: the source syncs, the single downloads and the songs downloaded again run side by side
    WORK_TYPES = (WorkType.SYNC_SOURCE, WorkType.DOWNLOAD, WorkType.REDOWNLOAD)
    NAME = "download"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"
    PAUSED_KEY = "downloads.is_paused"

    async def register_download_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("downloads.max_attempts", "int", 5, {"min": 1})
        await setting_service.register("downloads.pack_size", "int", 50, {"min": 1})
        await setting_service.register("downloads.parallel_works", "int", 3, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def pause_worker(self) -> None:
        # The songs the stopped works left downloading are orphans: they fail, and the module downloads them on resume
        await super().pause_worker()
        await self.clean_downloading_songs(skip_active=True)
        get_ws_hub().publish_change("works", [], [])

    async def read_parallel_works(self) -> int:
        return await self.read_setting("downloads.parallel_works")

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

    # region Running a work

    async def run_due_work(self, work: Work) -> None:
        if work.type == WorkType.SYNC_SOURCE:
            await self.run_sync_source_work(work)
        elif work.type == WorkType.REDOWNLOAD:
            await self.run_redownload_work(work)
        else:
            await self.run_download_work(work)

    async def run_sync_source_work(self, work: Work) -> None:
        entry = await self.find_source_entry(work)
        if entry is None:
            await self.delete_work(work.id)
            return

        await self.run_download_flow(work, entry, SongOrigin.PLAYLIST_SYNC)
        await self.reschedule_source_work(work, None)

    async def run_download_work(self, work: Work) -> None:
        source = {
            "type": work.payload["type"],
            "ref": work.payload["ref"],
            "options": {},
        }
        await self.run_download_flow(work, source, SongOrigin.SINGLE_DOWNLOAD)
        await self.delete_work(work.id)

    async def run_redownload_work(self, work: Work) -> None:
        pack_size = await self.read_setting("downloads.pack_size")
        download_flow = DownloadFlow(session_factory, get_module_registry(), self.build_download_cache_root(), pack_size)
        redownload_flow = RedownloadFlow(session_factory, get_module_registry(), download_flow)
        await redownload_flow.redownload_song(work)
        await self.delete_work(work.id)

    async def run_download_flow(self, work: Work, source: dict[str, Any], origin: int) -> None:
        pack_size = await self.read_setting("downloads.pack_size")
        download_flow = DownloadFlow(session_factory, get_module_registry(), self.build_download_cache_root(), pack_size)
        await download_flow.download_source(work, source, origin)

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
