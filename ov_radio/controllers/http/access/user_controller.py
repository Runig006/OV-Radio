from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.user_service import UserService

# The most names a search of the users gives
MAXIMUM_NAMES = 50


class UserController(BasicCrudController):
    PREFIX: str = "users"
    SERVICE_CLASS: type[BasicCrudService] = UserService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "password",
        "permissions",
    })

    async def search_names(
        self,
        search: str = Body(default="", max_length=255, embed=True),
        limit: int = Body(default=20, ge=1, le=MAXIMUM_NAMES, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # For sharing a playlist: anyone who sees the library may look users up by name, and gets nothing else of them
        return await UserService(session).search_names(search.strip(), limit)

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # The password hash never leaves the server
        values = super().serialize_model(model)
        values.pop("password")
        return values

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(Permission.LIBRARY_VIEW))]
        router.add_api_route("/names", self.search_names, methods=["QUERY"], name="names", dependencies=view)
        return router
