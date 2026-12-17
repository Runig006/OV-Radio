from typing import Any

from fastapi import APIRouter, Body, Depends

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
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
        enabled_names = []
        for module in get_module_registry().list_enabled_meta_modules():
            enabled_names.append(module.name)
        if not enabled_names:
            raise ValueError("No module looks for the metadata of songs")

        # Empty modules: every enabled meta module runs; the songs themselves are left as they are
        for name in modules:
            if name not in enabled_names:
                raise ValueError(f"{name} is not an enabled meta module")
        await get_meta_worker().queue_songs(ids, modules)
        return {"queued": len(ids)}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        return router
