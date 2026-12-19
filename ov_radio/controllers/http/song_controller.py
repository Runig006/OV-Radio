from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import utc_now
from ov_radio.models.song import Song
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class SongController(BasicCrudController):
    PREFIX: str = "songs"
    SERVICE_CLASS: type[BasicCrudService] = SongService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_MANAGE

    async def scrape_songs(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        modules: list[str] = Body(default=[], embed=True),
    ) -> dict[str, Any]:
        # Without a meta module nobody would look for the songs
        running_names = []
        for module in get_module_registry().list_running_meta_modules():
            running_names.append(module.name)
        if not running_names:
            raise ValueError("No module looks for the metadata of songs")

        # Empty modules: every running meta module runs; the songs themselves are left as they are
        for name in modules:
            if name not in running_names:
                raise ValueError(f"{name} is not a running meta module")
        await get_meta_worker().queue_songs(ids, modules)
        return {"queued": len(ids)}

    # region Redownload

    # A song is downloaded again by a running module that downloads single songs, from one of the external ids the song
    # has of the keys the module declares. The new file replaces the old one and the song goes to meta again

    async def list_song_downloads(
        self,
        id: int = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, str]]:
        song = await self.find_song(session, id)
        return get_module_registry().list_song_downloads(song)

    async def queue_redownload(
        self,
        id: int = Body(embed=True),
        module: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        song = await self.find_song(session, id)
        get_module_registry().find_song_download(song, module)

        # The same redownload waiting or running is not queued twice
        payload = {
            "song_id": id,
            "module": module,
        }
        work_service = WorkService(session)
        if await work_service.find_download_work(WorkType.REDOWNLOAD, payload) is not None:
            return {"queued": False}

        item = {
            "type": WorkType.REDOWNLOAD,
            "payload": payload,
            "run_at": utc_now(),
        }
        await work_service.save([item])
        get_download_worker().wake_worker()
        return {"queued": True}

    async def find_song(self, session: AsyncSession, song_id: int) -> Song:
        songs = await SongService(session).find_by_ids([song_id])
        if not songs:
            raise LookupError(f"Song {song_id} does not exist")
        return songs[0]

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        router.add_api_route("/downloads", self.list_song_downloads, methods=["QUERY"], name="downloads", dependencies=manage)
        router.add_api_route("/redownload", self.queue_redownload, methods=["POST"], status_code=202, name="redownload",
                             dependencies=manage)
        return router
