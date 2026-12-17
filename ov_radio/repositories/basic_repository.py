import base64
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.casts.searchable import fold_for_search
from ov_radio.database import begin_immediate
from ov_radio.models.base import Entity


class BasicRepository:
    # Sort of the lists when the client gives none; every sort ends by id
    DEFAULT_SORT: str = "id"

    def __init__(self, session: AsyncSession, model: type[Entity]):
        self.session = session
        self.model = model

    # region Query builders

    def get_column_names(self) -> list[str]:
        return list(self.model.__table__.columns.keys())

    def build_list_query(self) -> Select:
        statement = select(self.model)
        statement = statement.where(*self.build_visible_conditions())
        statement = statement.order_by(self.model.id)
        return statement

    def build_detail_query(self) -> Select:
        # Each repository adds the relations its detail loads
        return select(self.model)

    def build_scroll_query(self) -> Select:
        # What each row of a list loads, the same as its detail unless the repository says otherwise
        return self.build_detail_query()

    def build_visible_conditions(self) -> list[ColumnElement[bool]]:
        # Conditions of every list
        return []

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        raise ValueError(f"{self.model.__name__} has no search")

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        raise ValueError(f"{self.model.__name__} has no filter '{name}'")

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        # Never null: the cursor compares with it
        if name == "id":
            return self.model.id
        raise ValueError(f"{self.model.__name__} has no sort '{name}'")

    # endregion

    # region Read

    async def find_models_by_ids(self, ids: list[int], for_update: bool = False) -> list[Entity]:
        statement = select(self.model)
        statement = statement.where(self.model.id.in_(ids))
        if for_update:
            # Row lock, always in id order so two writers never wait on each other in a circle
            await begin_immediate(self.session)
            statement = statement.order_by(self.model.id)
            statement = statement.with_for_update()
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_detailed_models_by_ids(self, ids: list[int]) -> list[Entity]:
        statement = self.build_detail_query()
        statement = statement.where(self.model.id.in_(ids))
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_locked_detailed_models_by_ids(self, ids: list[int]) -> list[Entity]:
        # Fresh values, not the ones the session already had; the rows stay locked until the commit
        await begin_immediate(self.session)
        statement = self.build_detail_query()
        statement = statement.where(self.model.id.in_(ids))
        statement = statement.order_by(self.model.id)
        statement = statement.with_for_update()
        statement = statement.execution_options(populate_existing=True)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def get_page(self, page: int, page_size: int) -> list[Entity]:
        statement = self.build_list_query()
        statement = statement.limit(page_size)
        statement = statement.offset((page - 1) * page_size)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def get_scroll(self, after_id: int | None, limit: int) -> list[Entity]:
        # Keyset scroll by id: rows after the last id the client saw, stable even if rows are inserted meanwhile
        statement = self.build_list_query()
        if after_id is not None:
            statement = statement.where(self.model.id > after_id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def stream_models(self, statement: Select, batch_size: int) -> AsyncIterator[Entity]:
        # One query on a server side cursor: each loop asks for the next row, nothing is paged
        statement = statement.execution_options(yield_per=batch_size)
        result = await self.session.stream_scalars(statement)
        async for model in result:
            yield model

    # endregion

    # region Scroll

    async def scroll_models(
        self,
        search: str,
        filters: dict[str, Any],
        sort: str | None,
        direction: str,
        cursor: str | None,
        limit: int,
    ) -> tuple[list[Entity], str | None, int]:
        # The rows after the cursor, the cursor of the next ones (None at the end) and how many match in all
        conditions = self.build_visible_conditions()
        for word in fold_for_search(search).split():
            conditions.append(self.build_word_condition(word))
        for name, value in filters.items():
            conditions.append(self.build_filter_condition(name, value))

        count_statement = select(func.count())
        count_statement = count_statement.select_from(self.model)
        count_statement = count_statement.where(*conditions)
        total = await self.session.scalar(count_statement)

        sort_expression = self.build_sort(sort or self.DEFAULT_SORT, filters)
        statement = self.build_scroll_query()
        statement = statement.add_columns(sort_expression.label("sort_value"))
        statement = statement.where(*conditions)
        if cursor is not None:
            statement = statement.where(self.build_cursor_condition(cursor, sort_expression, direction))
        if direction == "desc":
            statement = statement.order_by(sort_expression.desc(), self.model.id.desc())
        else:
            statement = statement.order_by(sort_expression.asc(), self.model.id.asc())

        # One row more than asked says whether there is a next stretch
        statement = statement.limit(limit + 1)
        result = await self.session.execute(statement)
        rows = result.all()
        models = []
        for row in rows[:limit]:
            models.append(row[0])
        next_cursor = None
        if len(rows) > limit:
            last_row = rows[limit - 1]
            next_cursor = self.make_cursor(last_row[1], last_row[0].id)
        return models, next_cursor, total

    def build_cursor_condition(
        self,
        cursor: str,
        sort_expression: ColumnElement[Any],
        direction: str,
        id_expression: ColumnElement[int] | None = None,
    ) -> ColumnElement[bool]:
        # Rows after the cursor in (sort, id) order; id_expression is the model id unless a repository gives another
        if id_expression is None:
            id_expression = self.model.id
        sort_value, last_id = self.read_cursor(cursor, sort_expression)
        if direction == "desc":
            sort_is_after = sort_expression < sort_value
            id_is_after = id_expression < last_id
        else:
            sort_is_after = sort_expression > sort_value
            id_is_after = id_expression > last_id
        return or_(sort_is_after, and_(sort_expression == sort_value, id_is_after))

    def make_cursor(self, sort_value: Any, last_id: int) -> str:
        # Opaque to the client: the sort value and the id of the last row it received
        stored_value = sort_value
        if isinstance(sort_value, datetime):
            stored_value = sort_value.isoformat()
        payload = json.dumps([stored_value, last_id])
        return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")

    def read_cursor(self, cursor: str, sort_expression: ColumnElement[Any]) -> tuple[Any, int]:
        try:
            payload = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
            values = json.loads(payload)
            sort_value = values[0]
            if isinstance(sort_expression.type, DateTime):
                sort_value = datetime.fromisoformat(sort_value)
            last_id = int(values[1])
        except (ValueError, TypeError, IndexError) as error:
            raise ValueError("Invalid cursor") from error
        return sort_value, last_id

    # endregion

    # region Write

    async def add_models(self, models: list[Entity]) -> None:
        self.session.add_all(models)
        await self.session.flush()

    # endregion

    # region Delete

    async def delete_models_by_ids(self, ids: list[int]) -> None:
        # Not a bulk delete: bulk deletes bypass the session, so the change tracker would never see them
        models = await self.find_models_by_ids(ids, for_update=True)
        for model in models:
            await self.session.delete(model)
        await self.session.flush()

    async def delete_children_of(self, child_model: type[Entity], owner_column: str, owner_ids: list[int]) -> None:
        # Same reason as above: the children go through the session so the tracker sees them
        statement = select(child_model)
        statement = statement.where(getattr(child_model, owner_column).in_(owner_ids))
        statement = statement.order_by(child_model.id)
        result = await self.session.scalars(statement)
        for child in result.all():
            await self.session.delete(child)
        await self.session.flush()

    # endregion
