from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import Entity
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService


class SettingController(BasicCrudController):
    PREFIX: str = "settings"
    SERVICE_CLASS: type[BasicCrudService] = SettingService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    SAVE_FIELDS: frozenset[str] = frozenset({
        "key",
        "value",
    })

    async def list_settings(self, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
        service = SettingService(session)
        models = await service.find_all_settings()
        return self.serialize_models(models)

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
