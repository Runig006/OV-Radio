import json
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.account import Account, AccountStatus
from ov_radio.repositories.account_repository import AccountRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.secret_cipher import get_secret_cipher
from ov_radio.services.ws.ws_hub import get_ws_hub


class AccountService(BasicCrudService):
    # The accounts of the modules with an outside service. Their values are JSON kept encrypted: they come out in clear
    # only through read_values, for the class of the account, and never go anywhere else

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=AccountRepository(session))

    def announce_changes(self, saved_ids: list[int], deleted_ids: list[int]) -> None:
        # The front reads the accounts of the user again: the message says nothing of which, and carries no data
        get_ws_hub().publish_change("accounts", [], [])

    def encrypt_values(self, values: dict[str, Any]) -> str:
        return get_secret_cipher().encrypt(json.dumps(values))

    def read_values(self, account: Account) -> dict[str, Any]:
        return json.loads(get_secret_cipher().decrypt(account.values_encrypted))

    async def find_account(self, user_id: int | None, name: str) -> Account | None:
        return await self.repository.find_by_user_and_name(user_id, name)

    async def list_accounts(self, user_id: int | None) -> list[Account]:
        return await self.repository.find_by_user_id(user_id)

    async def find_due_accounts(self, names: list[str], now: datetime) -> list[Account]:
        return await self.repository.find_due(names, now)

    async def find_next_renew_at(self, names: list[str]) -> datetime | None:
        return await self.repository.find_next_renew_at(names)

    async def find_all_account_ids(self) -> list[int]:
        return await self.repository.find_all_ids()

    async def find_owner_names(self, account_ids: list[int]) -> dict[int, str | None]:
        return await self.repository.find_owner_names_by_ids(account_ids)

    async def connect_account(self, user_id: int | None, name: str, values: dict[str, Any],
                              renew_at: datetime | None) -> Account:
        # Connects the account or replaces the one there is. A null user_id never collides in the unique key, so the row is
        # looked for here with the table locked, and a second connect at once finds it
        await lock_for_save(self.session, Account.__tablename__)
        existing = await self.repository.find_by_user_and_name(user_id, name)
        item = {
            "user_id": user_id,
            "name": name,
            "values_encrypted": self.encrypt_values(values),
            "status": AccountStatus.CONNECTED,
            "last_error": None,
            "renew_at": renew_at,
        }
        if existing is not None:
            item["id"] = existing.id
        saved = await self.save([item])
        return saved[0]

    async def delete_account(self, user_id: int | None, name: str) -> Account:
        await lock_for_save(self.session, Account.__tablename__)
        existing = await self.repository.find_by_user_and_name(user_id, name)
        if existing is None:
            raise NotFoundError(f"There is no account {name} to disconnect")
        await self.delete([existing.id])
        return existing

    async def save_renewed(self, account_id: int, read_encrypted: str, values: dict[str, Any],
                           renew_at: datetime | None) -> bool:
        item = {
            "values_encrypted": self.encrypt_values(values),
            "status": AccountStatus.CONNECTED,
            "last_error": None,
            "renew_at": renew_at,
        }
        return await self.save_renew_result(account_id, read_encrypted, item)

    async def save_expired(self, account_id: int, read_encrypted: str, error_text: str) -> bool:
        item = {
            "status": AccountStatus.EXPIRED,
            "last_error": error_text,
            "renew_at": None,
        }
        return await self.save_renew_result(account_id, read_encrypted, item)

    async def save_renew_failure(self, account_id: int, read_encrypted: str, error_text: str,
                                 retry_at: datetime) -> bool:
        # The status stays: a temporary failure does not kill the account
        item = {
            "last_error": error_text,
            "renew_at": retry_at,
        }
        return await self.save_renew_result(account_id, read_encrypted, item)

    async def save_renew_result(self, account_id: int, read_encrypted: str, item: dict[str, Any]) -> bool:
        # What a renew ends with goes over the account only if it is still the one the renew started from: a renew that ends
        # after the account was connected again, or deleted, saves nothing. False then
        await lock_for_save(self.session, Account.__tablename__)
        found = await self.repository.find_models_by_ids([account_id])
        if not found or found[0].values_encrypted != read_encrypted:
            await self.session.rollback()
            return False
        item["id"] = account_id
        await self.save([item])
        return True
