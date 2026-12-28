from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.user import Permission, User
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.api_key_service import CORE_EXTERNAL_API_KEY, SECRET_COLUMNS, ApiKeyService
from ov_radio.services.crud.basic_crud_service import BasicCrudService


def check_key_modules(modules: list[str]) -> None:
    # A key can only open the core API and the modules that are installed and take API keys
    registry = get_module_registry()
    for name in modules:
        if name == CORE_EXTERNAL_API_KEY:
            continue
        loaded = registry.modules_by_name.get(name)
        if loaded is None or loaded.instance is None or not loaded.instance.ACCEPTS_API_KEYS:
            raise InvalidInputError(f"{name} is not a module that takes API keys")


class ApiKeyController(BasicCrudController):
    # Every user makes, sees, changes and deletes their own keys, with nothing but the session; the keys of another user
    # are for who manages the users
    PREFIX: str = "api-keys"
    SERVICE_CLASS: type[BasicCrudService] = ApiKeyService

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "modules",
    })

    async def list_models(
        self,
        list_filter: dict[str, Any] = Body(default_factory=dict, alias="filter", embed=True),
        page: dict[str, Any] = Body(default_factory=dict, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Only the keys of the user, whatever the filters ask for: the user is the one filter the keys have. Who manages
        # the users lists the keys the filters say
        visible_filter = list_filter
        if not user.can(Permission.USERS_MANAGE):
            visible_filter = dict(list_filter)
            visible_filter["filters"] = {
                "user_id": user.id,
            }
        return await super().list_models(list_filter=visible_filter, page=page, session=session)

    async def find_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        rows = await super().find_models(ids=ids, session=session)
        for row in rows:
            self.check_key_owner(row["user_id"], user)
        return rows

    async def create_key(
        self,
        user_id: int = Body(embed=True),
        name: str = Body(embed=True),
        modules: list[str] = Body(default_factory=list, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # {api_key, key}: the only time the key leaves the server
        self.check_key_owner(user_id, user)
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
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        # Here only names and modules change: a new key is made by POST /api-keys/create, so its secret is always the
        # server's
        ids = []
        for item in items:
            if "id" not in item:
                raise InvalidInputError("New API keys are made by POST /api-keys/create")
            if "modules" in item:
                check_key_modules(item["modules"])
            ids.append(item["id"])
        await self.check_locked_key_owners(ids, session, user)
        return await super().save_models(items, session)

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        await self.check_locked_key_owners(ids, session, user)
        await super().delete_models(ids=ids, session=session)

    async def check_locked_key_owners(self, ids: list[int], session: AsyncSession, user: User) -> None:
        # The keys are read locked until the commit: the ones checked are the ones that change
        for api_key in await ApiKeyService(session).find_locked_by_ids(ids):
            self.check_key_owner(api_key.user_id, user)

    def check_key_owner(self, owner_id: int, user: User) -> None:
        if owner_id != user.id and not user.can(Permission.USERS_MANAGE):
            raise ForbiddenError(f"Missing permission {Permission.USERS_MANAGE.value}")

    async def list_key_modules(self) -> list[dict[str, Any]]:
        # What a key can open, for every user to switch it on in their keys: the core API first, then the installed
        # modules that take API keys, and whether each one runs now
        core = {
            "name": CORE_EXTERNAL_API_KEY,
            "is_running": True,
        }
        modules = [core]
        for loaded in get_module_registry().list_loaded_modules():
            if loaded.instance is None or not loaded.instance.ACCEPTS_API_KEYS:
                continue
            module = {
                "name": loaded.name,
                "is_running": loaded.is_running,
            }
            modules.append(module)
        return modules

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # The hash and the encrypted key never leave the server
        values = super().serialize_model(model)
        for column in SECRET_COLUMNS:
            values.pop(column)
        return values

    def build_router(self) -> APIRouter:
        # Every route only asks for the session: whose keys the user reaches is decided in each one
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        router.add_api_route("/list", self.list_models, methods=["QUERY"], name="list")
        router.add_api_route("/find", self.find_models, methods=["QUERY"], name="find")
        router.add_api_route("/save", self.save_models, methods=["POST"], name="save")
        router.add_api_route("/delete", self.delete_models, methods=["DELETE"], status_code=204, name="delete")
        router.add_api_route("/create", self.create_key, methods=["POST"], status_code=201, name="create")
        router.add_api_route("/modules", self.list_key_modules, methods=["QUERY"], name="modules")
        return router
