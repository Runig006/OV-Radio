from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.workers.pipelines.download_worker import get_download_worker


class SettingController(BasicCrudController):
    PREFIX: str = "settings"
    SERVICE_CLASS: type[BasicCrudService] = SettingService

    VIEW_PERMISSION: Permission = Permission.SETTINGS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.SETTINGS_MANAGE

    SAVE_FIELDS: frozenset[str] = frozenset({
        "key",
        "value",
    })

    async def list_settings(self, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
        service = SettingService(session)
        models = await service.find_all_settings()
        return self.serialize_models(models)

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # A setting of a module may be what its service refused (the cookies): its block goes away and the module is tried
        # again at once
        rows = await super().save_models(items=items, session=session)
        blocks = get_module_registry().blocks
        for row in rows:
            module_name = row["key"].split(".")[0]
            blocks.remove_block(module_name)
        await get_download_worker().release_blocked_works()
        return rows

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/list", self.list_settings, methods=["QUERY"], name="list", dependencies=view)
        router.add_api_route("/find", self.find_models, methods=["QUERY"], name="find", dependencies=view)
        router.add_api_route("/save", self.save_models, methods=["POST"], name="save", dependencies=manage)
        router.add_api_route("/delete", self.delete_models, methods=["DELETE"], status_code=204, name="delete", dependencies=manage)
        return router

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # Every setting says whether it has a value; a secret never sends it
        values = super().serialize_model(model)
        values["is_set"] = model.value is not None and model.value != ""
        if model.type == "secret":
            values["value"] = None
        return values
