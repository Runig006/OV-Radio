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
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.pipelines.download_flow import DownloadFlow
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

logger = logging.getLogger(__name__)

# Playlists read per page when seeding
SEED_PAGE_SIZE = 100


class DownloadWorker(BasicPipelineWorker):
    # Downloads to the database: the source syncs and the single downloads run side by side
    WORK_TYPES = (WorkType.SYNC_SOURCE, WorkType.DOWNLOAD)
    NAME = "download"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"

    async def register_download_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("downloads.max_attempts", "int", 5, {"min": 1})
        await setting_service.register("downloads.sync_interval_hours", "int", 24, {"min": 1})
        await setting_service.register("downloads.pack_size", "int", 50, {"min": 1})
        await setting_service.register("downloads.parallel_works", "int", 3, {"min": 1})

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
        async with session_factory() as session:
            song_service = SongService(session)
            song_ids = await song_service.find_song_ids_by_file_status(FileStatus.DOWNLOADING)
            items = []
            for song_id in song_ids:
                item = {
                    "id": song_id,
                    "file_status": FileStatus.FAILED,
                }
                items.append(item)
            await song_service.save(items)
        if song_ids:
            logger.error(f"Songs {song_ids} failed: {error}")
        return len(song_ids)

    async def seed_source_works(self) -> None:
        # Every playlist source without a SYNC_SOURCE work gets one
        async with session_factory() as session:
            playlist_service = PlaylistService(session)
            work_service = WorkService(session)
            default_hours = await SettingService(session).get_value("downloads.sync_interval_hours")

            after_id = None
            while True:
                playlists = await playlist_service.scroll(after_id, SEED_PAGE_SIZE)
                for playlist in playlists:
                    await self.seed_playlist_works(work_service, playlist.id, playlist.sources, default_hours)
                if len(playlists) < SEED_PAGE_SIZE:
                    break
                after_id = playlists[-1].id

    async def seed_saved_playlists(self, playlists: list[dict[str, Any]]) -> None:
        # The playlists as the save gave them back: their new sources get a work and the worker looks at them
        async with session_factory() as session:
            work_service = WorkService(session)
            default_hours = await SettingService(session).get_value("downloads.sync_interval_hours")
            for playlist in playlists:
                await self.seed_playlist_works(work_service, playlist["id"], playlist["sources"], default_hours)
        self.wake_worker()

    async def seed_playlist_works(self, work_service: WorkService, playlist_id: int,
                                  sources: list[dict[str, Any]] | None, default_hours: int) -> None:
        items = []
        for source in sources or []:
            existing_work = await work_service.find_source_work(playlist_id, source["id"])
            if existing_work is not None:
                continue
            run_at = utc_now()
            if source.get("synced_at") is not None:
                interval_hours = self.choose_interval_hours(source, default_hours)
                run_at = datetime.fromisoformat(source["synced_at"]) + timedelta(hours=interval_hours)
            item = {
                "type": WorkType.SYNC_SOURCE,
                "playlist_id": playlist_id,
                "source_id": source["id"],
                "payload": {},
                "run_at": run_at,
            }
            items.append(item)
        await work_service.save(items)

    def choose_interval_hours(self, source: dict[str, Any], default_hours: int) -> int:
        if source.get("sync_interval_hours") is not None:
            return source["sync_interval_hours"]
        return default_hours

    # endregion

    # region Running a work

    async def run_due_work(self, work: Work) -> None:
        if work.type == WorkType.SYNC_SOURCE:
            await self.run_sync_source_work(work)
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
        # A source goes back to its normal schedule, keeping the error when it has one
        entry = await self.find_source_entry(work)
        if entry is None:
            await self.delete_work(work.id)
            return

        default_hours = await self.read_setting("downloads.sync_interval_hours")
        interval_hours = self.choose_interval_hours(entry, default_hours)
        item = {
            "id": work.id,
            "attempts": 0,
            "last_error": last_error,
            "run_at": utc_now() + timedelta(hours=interval_hours),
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
