from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.sessions import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.database.base import Entity
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.api_key_service import SECRET_COLUMNS, ApiKeyService
from ov_radio.services.crud.basic_crud_service import BasicCrudService


def check_key_modules(modules: list[str]) -> None:
    # A key can only open modules that are installed and take API keys
    registry = get_module_registry()
    for name in modules:
        loaded = registry.modules_by_name.get(name)
        if loaded is None or loaded.instance is None or not loaded.instance.ACCEPTS_API_KEYS:
            raise InvalidInputError(f"{name} is not a module that takes API keys")


class ApiKeyController(BasicCrudController):
    PREFIX: str = "api-keys"
    SERVICE_CLASS: type[BasicCrudService] = ApiKeyService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "modules",
    })

    async def create_key(
        self,
        user_id: int = Body(embed=True),
        name: str = Body(embed=True),
        modules: list[str] = Body(default_factory=list, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # {api_key, key}: the only time the key leaves the server
        check_key_modules(modules)
        api_key, key = await ApiKeyService(session).create_key(user_id, name, modules)
        return {
            "api_key": self.serialize_model(api_key),
            "key": key,
        }

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # Here only names and modules change: a new key is made by POST /api-keys/create, so its secret is always the
        # server's
        for item in items:
            if "id" not in item:
                raise InvalidInputError("New API keys are made by POST /api-keys/create")
            if "modules" in item:
                check_key_modules(item["modules"])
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
