from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.api_key import ApiKey
from ov_radio.repositories.basic_repository import BasicRepository


class ApiKeyRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=ApiKey)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "user_id":
            return ApiKey.user_id == value
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return ApiKey.name
        return super().build_sort(name, filters)

    async def find_by_key_hash(self, key_hash: str) -> ApiKey | None:
        statement = select(ApiKey)
        statement = statement.where(ApiKey.key_hash == key_hash)
        return await self.session.scalar(statement)

    async def find_encrypted_by_user_id(self, user_id: int) -> list[ApiKey]:
        # The keys of a user that have their encrypted copy
        statement = select(ApiKey)
        statement = statement.where(ApiKey.user_id == user_id)
        statement = statement.where(ApiKey.key_encrypted.is_not(None))
        statement = statement.order_by(ApiKey.id)
        result = await self.session.scalars(statement)
        return list(result.all())
