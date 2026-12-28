from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository


class UserRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=User)

    async def find_by_name(self, name: str) -> User | None:
        statement = select(User).where(User.name == name)
        return await self.session.scalar(statement)

    async def search_names(self, text: str, limit: int) -> list[tuple[int, str]]:
        # Only the id and the name: the rest of a user is for whoever manages them
        statement = select(User.id, User.name)
        if text != "":
            statement = statement.where(User.name.contains(text, autoescape=True))
        statement = statement.order_by(User.name, User.id)
        statement = statement.limit(limit)
        result = await self.session.execute(statement)
        return list(result.tuples().all())

    async def count_users_with_permission(self, permission: str, excluded_ids: list[int]) -> int:
        # How many users have the permission, the excluded ones aside. Permissions is a JSON list of strings: a user has
        # one when the text of the list has it between its quotes
        permissions_text = cast(User.permissions, String)
        statement = select(func.count())
        statement = statement.select_from(User)
        statement = statement.where(permissions_text.contains(f'"{permission}"', autoescape=True))
        statement = statement.where(User.id.not_in(excluded_ids))
        return await self.session.scalar(statement)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return User.name
        return super().build_sort(name, filters)
