from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.database import get_session
from ov_radio.memory_models.sync_job import SyncJob
from ov_radio.models.song import SongOrigin
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.workers.sync_queue import get_sync_queue


class PlaylistController(BasicCrudController):
    PREFIX: str = "playlists"
    SERVICE_CLASS: type[BasicCrudService] = PlaylistService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.PLAYLISTS_MANAGE

    async def sync_playlist(
        self,
        id: int = Body(),
        source_id: str | None = Body(default=None),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, int]:
        # Every source of the playlist, or only the one asked for; a source already queued or running is not queued again
        models = await PlaylistService(session).find_by_ids([id])
        if not models:
            raise HTTPException(status_code=404, detail=f"playlists [{id}] do not exist")
        sources = models[0].sources or []
        if source_id is not None:
            chosen = []
            for source in sources:
                if source["id"] == source_id:
                    chosen.append(source)
            if not chosen:
                raise HTTPException(status_code=404, detail=f"Source {source_id} does not exist in playlist {id}")
            sources = chosen

        queued = 0
        for source in sources:
            job = SyncJob(playlist_id=id, source=source, origin=SongOrigin.PLAYLIST_SYNC)
            if get_sync_queue().add(job):
                queued += 1
        return {"queued": queued}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/sync", self.sync_playlist, methods=["POST"], status_code=202, name="sync", dependencies=manage)
        return router
