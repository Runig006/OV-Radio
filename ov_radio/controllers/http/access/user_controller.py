from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.user import Permission, User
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

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        # Nobody gives a permission they do not have, to themselves or to anybody else: a saved user gets only
        # permissions of the user that saves it, and keeps the ones it had. The users are read locked until the commit,
        # so the permissions they are checked with are the ones the save changes
        ids = []
        for item in items:
            self.check_save_fields(item)
            if "id" in item:
                ids.append(item["id"])
        held_by_user_id = {}
        for saved_user in await UserService(session).find_locked_by_ids(ids):
            held_by_user_id[saved_user.id] = saved_user.permissions
        for item in items:
            if "permissions" in item:
                held_permissions = held_by_user_id.get(item.get("id"), [])
                self.check_given_permissions(item["permissions"], held_permissions, user)
        return await super().save_models(items=items, session=session)

    def check_save_fields(self, item: dict[str, Any]) -> None:
        super().check_save_fields(item)
        if "permissions" in item and not isinstance(item["permissions"], list):
            raise InvalidInputError("The permissions of a user are a list")

    def check_given_permissions(self, permissions: list[Any], held_permissions: list[str], user: User) -> None:
        for permission in permissions:
            if permission not in held_permissions and permission not in user.permissions:
                raise ForbiddenError(f"Missing permission {permission}")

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
