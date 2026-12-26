from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.database.base import Entity
from ov_radio.models.not_duplicate import NotDuplicate
from ov_radio.repositories.basic_repository import BasicRepository


class NotDuplicateRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=NotDuplicate)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "kind":
            return NotDuplicate.kind == value
        return super().build_filter_condition(name, value)

    async def find_pairs(self, kind: str, first_ids: list[int], second_ids: list[int]) -> list[NotDuplicate]:
        # The pairs of a kind among those ids; the caller keeps the ones it asked for
        statement = select(NotDuplicate)
        statement = statement.where(NotDuplicate.kind == kind)
        statement = statement.where(NotDuplicate.first_id.in_(first_ids))
        statement = statement.where(NotDuplicate.second_id.in_(second_ids))
        statement = statement.order_by(NotDuplicate.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_existing_ids(self, model: type[Entity], ids: list[int]) -> set[int]:
        # Which of the ids are rows of the table of the pairs
        statement = select(model.id)
        statement = statement.where(model.id.in_(ids))
        result = await self.session.scalars(statement)
        return set(result.all())
