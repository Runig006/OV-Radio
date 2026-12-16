from typing import Any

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
