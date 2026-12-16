from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import utc_now
from ov_radio.models.song import InfoStatus
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class SongController(BasicCrudController):
    PREFIX: str = "songs"
    SERVICE_CLASS: type[BasicCrudService] = SongService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_MANAGE

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # Only what a person saves goes through this route: modules save with the service and read the date
        edited_at = utc_now()
        for item in items:
            item["manual_edited_at"] = edited_at
        return await super().save_models(items, session)

    async def scrape_songs(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # Without a meta module nobody would take the songs out of PENDING
        if not get_module_registry().list_meta_modules():
            raise ValueError("No module looks for the metadata of songs")

        # Back to PENDING, so the modules do not skip the ones already tagged
        song_items = []
        for song_id in ids:
            song_item = {
                "id": song_id,
                "info_status": InfoStatus.PENDING,
            }
            song_items.append(song_item)
        await SongService(session).save(song_items)

        # One work per pack: a failed one only repeats its own songs
        pack_size = await SettingService(session).get_value("downloads.pack_size")
        work_items = []
        for start in range(0, len(ids), pack_size):
            work_item = {
                "type": WorkType.META,
                "payload": {"song_ids": ids[start:start + pack_size]},
                "run_at": utc_now(),
            }
            work_items.append(work_item)
        await WorkService(session).save(work_items)
        get_meta_worker().wake_worker()
        return {"queued": len(ids)}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        return router
