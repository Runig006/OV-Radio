from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.account import Account, AccountStatus
from ov_radio.models.user import Permission, User
from ov_radio.modules.accounts.account_folders import remove_account_dir
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.account_service import AccountService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.system.account_worker import get_account_worker


class AccountController(HttpController):
    # The external accounts of the modules: the ones of the user of the request, and the ones of the server for who manages
    # the settings. Nobody, the admin included, sees or touches the account of another user, and the values of an account
    # never come out of the server
    PREFIX: str = "accounts"

    async def list_types(self) -> list[dict[str, Any]]:
        return get_module_registry().list_account_types()

    async def list_accounts(
        self,
        scope: AccountScope = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        accounts = await AccountService(session).list_accounts(self.read_owner_id(scope, user))
        rows = []
        for account in accounts:
            rows.append(self.serialize_account(account))
        return rows

    async def connect_account(
        self,
        name: str = Body(embed=True),
        scope: AccountScope = Body(embed=True),
        values: dict[str, Any] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Connects the account or replaces the one there is. The values are checked with the service first: a rejected one
        # leaves the old account as it was. The block of the account goes away and the works that wait for the module look
        # at their accounts again
        owner_id = self.read_owner_id(scope, user)
        registry = get_module_registry()
        module, account_class = registry.find_account_type(name)
        if scope not in account_class.SCOPES:
            raise InvalidInputError(f"The account {name} has no {scope.value} scope")
        account = account_class(None, {}, None)
        # No transaction stays open while the service answers
        await session.commit()
        await account.connect(values)
        saved = await AccountService(session).connect_account(owner_id, name, account.values, account.get_renew_at())
        row = self.serialize_account(saved)
        registry.blocks.remove_account_block(module.name, saved.id)
        await get_download_worker().release_blocked_works()
        get_account_worker().wake_worker()
        return row

    async def delete_account(
        self,
        name: str = Body(embed=True),
        scope: AccountScope = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        # Its folder goes at once and so does its block; the works that waited for the module look at their accounts again
        owner_id = self.read_owner_id(scope, user)
        registry = get_module_registry()
        module_name = registry.find_account_module_name(name)
        deleted = await AccountService(session).delete_account(owner_id, name)
        remove_account_dir(deleted.id)
        registry.blocks.remove_account_block(module_name, deleted.id)
        await get_download_worker().release_blocked_works()

    def read_owner_id(self, scope: AccountScope, user: User) -> int | None:
        # The user of the scope user is always the one of the request; the scope server needs who manages the settings
        if scope == AccountScope.USER:
            return user.id
        if not user.can(Permission.SETTINGS_MANAGE):
            raise ForbiddenError(f"Missing permission {Permission.SETTINGS_MANAGE.value}")
        return None

    def serialize_account(self, account: Account) -> dict[str, Any]:
        # Neither the values nor their encrypted copy are here
        renew_at = None
        if account.renew_at is not None:
            renew_at = account.renew_at.isoformat()
        return {
            "id": account.id,
            "name": account.name,
            "status": AccountStatus(account.status).name.lower(),
            "last_error": account.last_error,
            "renew_at": renew_at,
            "updated_at": account.updated_at.isoformat(),
        }

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        router.add_api_route("/types", self.list_types, methods=["QUERY"], name="types")
        router.add_api_route("/list", self.list_accounts, methods=["QUERY"], name="list")
        router.add_api_route("/connect", self.connect_account, methods=["POST"], name="connect")
        router.add_api_route("/delete", self.delete_account, methods=["DELETE"], status_code=204, name="delete")
        return router
