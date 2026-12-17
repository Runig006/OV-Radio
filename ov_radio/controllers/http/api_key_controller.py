from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import Entity
from ov_radio.models.user import Permission
from ov_radio.services.crud.api_key_service import SECRET_COLUMNS, ApiKeyService
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class ApiKeyController(BasicCrudController):
    PREFIX: str = "api-keys"
    SERVICE_CLASS: type[BasicCrudService] = ApiKeyService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    async def create_key(
        self,
        user_id: int = Body(embed=True),
        name: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # {api_key, key}: the only time the key leaves the server
        api_key, key = await ApiKeyService(session).create_key(user_id, name)
        return {
            "api_key": self.serialize_model(api_key),
            "key": key,
        }

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # Here only names change: a new key is made by POST /api-keys/create, so its secret is always the server's
        for item in items:
            if "id" not in item:
                raise ValueError("New API keys are made by POST /api-keys/create")
        return await super().save_models(items, session)

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # The hash and the encrypted key never leave the server
        values = super().serialize_model(model)
        for column in SECRET_COLUMNS:
            values.pop(column)
        return values

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/create", self.create_key, methods=["POST"], status_code=201, name="create", dependencies=manage)
        return router
