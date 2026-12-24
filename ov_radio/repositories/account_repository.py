from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.account import Account, AccountStatus
from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository


class AccountRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Account)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Account.name
        return super().build_sort(name, filters)

    def build_owner_condition(self, user_id: int | None) -> ColumnElement[bool]:
        # A null user_id is the server: it is compared with IS NULL
        if user_id is None:
            return Account.user_id.is_(None)
        return Account.user_id == user_id

    async def find_by_user_and_name(self, user_id: int | None, name: str) -> Account | None:
        statement = select(Account)
        statement = statement.where(self.build_owner_condition(user_id))
        statement = statement.where(Account.name == name)
        return await self.session.scalar(statement)

    async def find_by_user_id(self, user_id: int | None) -> list[Account]:
        statement = select(Account)
        statement = statement.where(self.build_owner_condition(user_id))
        statement = statement.order_by(Account.name)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_due(self, names: list[str], now: datetime) -> list[Account]:
        # The connected accounts of those types whose renew is due, the oldest due first
        statement = select(Account)
        statement = statement.where(Account.name.in_(names))
        statement = statement.where(Account.status == AccountStatus.CONNECTED)
        statement = statement.where(Account.renew_at.is_not(None))
        statement = statement.where(Account.renew_at <= now)
        statement = statement.order_by(Account.renew_at, Account.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_next_renew_at(self, names: list[str]) -> datetime | None:
        statement = select(Account.renew_at)
        statement = statement.where(Account.name.in_(names))
        statement = statement.where(Account.status == AccountStatus.CONNECTED)
        statement = statement.where(Account.renew_at.is_not(None))
        statement = statement.order_by(Account.renew_at)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    async def find_all_ids(self) -> list[int]:
        statement = select(Account.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_owner_names_by_ids(self, account_ids: list[int]) -> dict[int, str | None]:
        # The name of the user of each account; None for the one of the server
        statement = select(Account.id, User.name)
        statement = statement.outerjoin(User, User.id == Account.user_id)
        statement = statement.where(Account.id.in_(account_ids))
        result = await self.session.execute(statement)
        owner_names = {}
        for account_id, owner_name in result.all():
            owner_names[account_id] = owner_name
        return owner_names
