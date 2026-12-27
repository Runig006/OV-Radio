import logging
import shutil
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import lock_for_save, session_factory
from ov_radio.models.song import FileStatus, SongOrigin
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.download_flow import DownloadFlow
from ov_radio.modules.pipelines.import_flow import ImportFlow
from ov_radio.modules.pipelines.payloads.import_songs_payload import ImportSongsPayload
from ov_radio.modules.pipelines.payloads.import_source_payload import ImportSourcePayload
from ov_radio.modules.pipelines.payloads.radio_source_payload import RadioSourcePayload
from ov_radio.modules.pipelines.payloads.sync_source_payload import SyncSourcePayload
from ov_radio.modules.pipelines.radio_source_flow import RadioSourceFlow
from ov_radio.modules.pipelines.song_download_flow import SongDownloadFlow
from ov_radio.modules.pipelines.sync_source_flow import SyncSourceFlow
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.account_service import AccountService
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
    # Downloads to the database: the imports, which download a source or songs and then run meta, the syncs of the
    # sources of the playlists, the loads of the sources of the radios, and the downloads they wait for, side by side
    WORK_TYPES = (
        WorkType.SYNC_SOURCE,
        WorkType.DOWNLOAD,
        WorkType.SONG_DOWNLOAD,
        WorkType.IMPORT,
        WorkType.RADIO_SOURCE,
    )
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
        # A source without an open sync gets one when its schedule has a time; the next scheduled sync of one is moved
        # to the time it has now, or goes when it has none. The table is locked before each read, as a delete commits
        items = []
        for source in sources or []:
            run_at = self.find_source_run_at(source)
            await lock_for_save(work_service.session, Work.__tablename__)
            existing_work = await work_service.find_open_source_work(source["id"], [])
            if existing_work is None:
                if run_at is not None:
                    items.append(self.build_sync_item(playlist_id, source, run_at))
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

    def build_sync_item(self, playlist_id: int, source: dict[str, Any], run_at: datetime) -> dict[str, Any]:
        # The sync uses the accounts of the user that added the source, whoever asks for it
        payload = SyncSourcePayload(
            playlist_id=playlist_id,
            account_user_id=source.get("user_id"),
        )
        return {
            "type": WorkType.SYNC_SOURCE,
            "source_id": source["id"],
            "payload": payload.to_payload(),
            "run_at": run_at,
        }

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
        # Only the next scheduled sync is moved or deleted: a running work, one that waits for its import, one retrying
        # after a failure, a parked one and one asked for now are left alone
        if work.id in self.running_tasks or work.run_at is None:
            return False
        if work.attempts != 0:
            return False
        return utc_now() < work.run_at < PARKED_RUN_AT

    async def queue_source_syncs(self, playlist_id: int, sources: list[dict[str, Any]]) -> int:
        # The sources sync now: one without an open sync gets one, one whose sync waits is moved to now and starts
        # clean, without attempts nor old error. One that is syncing already is left as it is. Answers how many were
        # queued. The works of the table are locked from the look to the save
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
            work_service = WorkService(session)
            now = utc_now()
            items = []
            for source in sources:
                work = await work_service.find_open_source_work(source["id"], [])
                if work is None:
                    items.append(self.build_sync_item(playlist_id, source, now))
                    continue
                if work.id in self.running_tasks or work.run_at is None:
                    continue
                payload = SyncSourcePayload.from_payload(work.payload)
                payload.account_user_id = source.get("user_id")
                item = {
                    "id": work.id,
                    "payload": payload.to_payload(),
                    "run_at": now,
                    "attempts": 0,
                    "last_error": None,
                }
                items.append(item)
            await work_service.save(items)
        self.wake_worker()
        return len(items)

    # endregion

    # region Queueing

    async def queue_songs(self, song_ids: list[int], account_user_id: int | None) -> list[int]:
        # The one way to ask for the download of songs: an import of them, with the accounts of account_user_id. A song
        # that an open download or import of songs has is left out. Answers the ids queued. The works of the table are
        # locked from the look to the save, so two calls never queue the same song
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
            work_service = WorkService(session)
            known_ids = await work_service.find_song_ids_of_open_works([WorkType.SONG_DOWNLOAD, WorkType.IMPORT])
            queued_ids = []
            for song_id in song_ids:
                if song_id not in known_ids:
                    known_ids.add(song_id)
                    queued_ids.append(song_id)
            if queued_ids:
                payload = ImportSongsPayload(
                    song_ids=queued_ids,
                    account_user_id=account_user_id,
                )
                item = {
                    "type": WorkType.IMPORT,
                    "payload": payload.to_payload(),
                    "run_at": utc_now(),
                }
                await work_service.save([item])
        if queued_ids:
            self.wake_worker()
        return queued_ids

    async def queue_source(self, source: dict[str, Any], hint: dict[str, Any] | None,
                           account_user_id: int | None) -> bool:
        # A single download: the import of the source, with the hint of what its finder believes the song is. False when
        # the same source with the same hint is open already. The works of the table are locked from the look to the
        # save
        song_hint = None
        if hint is not None:
            song_hint = SongHint.from_payload(hint)
        payload = ImportSourcePayload(
            source=source,
            origin=SongOrigin.SINGLE_DOWNLOAD,
            hint=song_hint,
            account_user_id=account_user_id,
        )
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
            work_service = WorkService(session)
            values = {
                "source": source,
                "hint": hint,
            }
            if await work_service.find_open_work(WorkType.IMPORT, values) is not None:
                await session.commit()
                return False
            item = {
                "type": WorkType.IMPORT,
                "payload": payload.to_payload(),
                "run_at": utc_now(),
            }
            await work_service.save([item])
        self.wake_worker()
        return True

    async def queue_radio_source(self, radio_id: int, source: dict[str, Any], account_user_id: int | None) -> bool:
        # The load of a source into the queue of a radio, once. False when the same source of the radio is open already.
        # The works of the table are locked from the look to the save
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
            work_service = WorkService(session)
            values = {
                "radio_id": radio_id,
                "source": source,
            }
            if await work_service.find_open_work(WorkType.RADIO_SOURCE, values) is not None:
                await session.commit()
                return False
            payload = RadioSourcePayload(
                radio_id=radio_id,
                source=source,
                account_user_id=account_user_id,
            )
            item = {
                "type": WorkType.RADIO_SOURCE,
                "payload": payload.to_payload(),
                "run_at": utc_now(),
            }
            await work_service.save([item])
        get_ws_hub().publish_change("radios", [radio_id], [])
        self.wake_worker()
        return True

    # endregion

    # region Running a work

    async def run_due_work(self, work: Work) -> Any:
        pack_size = await self.read_setting("downloads.pack_size")
        registry = get_module_registry()
        cache_root = self.build_download_cache_root()
        if work.type == WorkType.SYNC_SOURCE:
            return await SyncSourceFlow(session_factory).sync_source(work)
        if work.type == WorkType.IMPORT:
            return await ImportFlow(session_factory, pack_size).import_songs(work)
        if work.type == WorkType.RADIO_SOURCE:
            return await RadioSourceFlow(session_factory).load_source(work)
        if work.type == WorkType.SONG_DOWNLOAD:
            return await SongDownloadFlow(session_factory, registry, cache_root).download_songs(work)
        return await DownloadFlow(session_factory, registry, cache_root, pack_size).download_source(work)

    async def build_next_works(self, session: AsyncSession, work: Work,
                               result_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
        # A source with an interval syncs again an interval after this sync ended, done or failed; a manual one waits to
        # be asked, and one asked for again meanwhile already has its sync
        if work.type != WorkType.SYNC_SOURCE:
            return []
        payload = SyncSourcePayload.from_payload(work.payload)
        playlists = await PlaylistService(session).find_by_ids([payload.playlist_id])
        if not playlists or await WorkService(session).find_open_source_work(work.source_id, [work.id]) is not None:
            return []
        items = []
        for source in playlists[0].sources or []:
            if source["id"] != work.source_id or source.get("sync_interval_hours") is None:
                continue
            run_at = utc_now() + timedelta(hours=source["sync_interval_hours"])
            items.append(self.build_sync_item(playlists[0].id, source, run_at))
        return items

    def announce_work_state(self, work: Work) -> None:
        # A radio says whether a source of it is loading
        if work.type == WorkType.RADIO_SOURCE:
            payload = RadioSourcePayload.from_payload(work.payload)
            get_ws_hub().publish_change("radios", [payload.radio_id], [])

    # endregion


@lru_cache
def get_download_worker() -> DownloadWorker:
    return DownloadWorker()
