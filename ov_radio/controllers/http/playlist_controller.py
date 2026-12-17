from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import utc_now
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker


class PlaylistController(BasicCrudController):
    PREFIX: str = "playlists"
    SERVICE_CLASS: type[BasicCrudService] = PlaylistService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.PLAYLISTS_MANAGE

    async def scroll_songs(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        cursor: str | None = Body(default=None, embed=True),
        limit: int = Body(default=50, ge=1, le=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        service = PlaylistService(session)
        songs, next_cursor, total = await service.list_songs(playlist_id, cursor, limit)
        return {"items": self.serialize_models(songs), "next_cursor": next_cursor, "total": total}

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # A source that is new gets its sync work at once
        saved = await super().save_models(items, session)
        await get_download_worker().seed_saved_playlists(saved)
        return saved

    async def queue_playlist_sync(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        source_id: str | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # Every source of the playlist, or the given one, syncs now
        playlists = await PlaylistService(session).find_by_ids([playlist_id])
        if not playlists:
            raise HTTPException(status_code=404, detail=f"playlists [{playlist_id}] do not exist")

        sources = []
        for source in playlists[0].sources or []:
            if source_id is None or source["id"] == source_id:
                sources.append(source)
        if source_id is not None and not sources:
            raise HTTPException(status_code=404, detail=f"source {source_id} does not exist in playlist {playlist_id}")

        # A source without work gets one, one that has it is moved to now and starts clean: no attempts, no old error
        work_service = WorkService(session)
        now = utc_now()
        items = []
        for source in sources:
            work = await work_service.find_source_work(playlist_id, source["id"])
            if work is None:
                item = {
                    "type": WorkType.SYNC_SOURCE,
                    "playlist_id": playlist_id,
                    "source_id": source["id"],
                    "payload": {},
                    "run_at": now,
                }
            else:
                item = {
                    "id": work.id,
                    "run_at": now,
                    "attempts": 0,
                    "last_error": None,
                }
            items.append(item)
        await work_service.save(items)
        get_download_worker().wake_worker()
        return {"queued": len(items)}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/songs", self.scroll_songs, methods=["QUERY"], name="songs", dependencies=view)
        router.add_api_route("/sync", self.queue_playlist_sync, methods=["POST"], status_code=202, name="sync", dependencies=manage)
        return router
