import base64
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.casts.searchable import fold_for_search
from ov_radio.database.base import Entity
from ov_radio.database.sessions import begin_immediate
from ov_radio.errors.invalid_input_error import InvalidInputError


ASCENDING = "asc"
DESCENDING = "desc"
RANDOM_SORT = "random"
DEFAULT_PAGE_SIZE = 50


def read_direction(direction: str) -> str:
    if direction not in (ASCENDING, DESCENDING):
        raise InvalidInputError(f"Direction must be {ASCENDING} or {DESCENDING}")
    return direction


def read_page_number(value: Any, key: str, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise InvalidInputError(f"Page '{key}' must be a whole number from {minimum}")
    return value


# Checks of the values of the filters that more than one repository takes
def check_list_filter(name: str, value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidInputError(f"Filter '{name}' needs a list")
    return value


def check_true_filter(name: str, value: Any) -> None:
    if value is not True:
        raise InvalidInputError(f"Filter '{name}' only takes true")


def check_year_filter(name: str, value: Any) -> int:
    if type(value) is not int:
        raise InvalidInputError(f"Filter '{name}' needs a year")
    return value


def check_count_filter(name: str, value: Any) -> int:
    if type(value) is not int or value < 0:
        raise InvalidInputError(f"Filter '{name}' needs a whole number from 0")
    return value


def check_bool_filter(name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise InvalidInputError(f"Filter '{name}' needs true or false")
    return value


class BasicRepository:
    # Sort of the lists when the client gives none; every sort ends by id
    DEFAULT_SORT: str = "id"

    def __init__(self, session: AsyncSession, model: type[Entity]):
        self.session = session
        self.model = model

    # region Query builders

    def get_column_names(self) -> list[str]:
        return list(self.model.__table__.columns.keys())

    def build_detail_query(self) -> Select:
        # Each repository adds the relations its detail loads
        return select(self.model)

    def build_scroll_query(self) -> Select:
        # What each row of a list loads, the same as its detail unless the repository says otherwise
        return self.build_detail_query()

    def build_visible_conditions(self, filters: dict[str, Any]) -> list[ColumnElement[bool]]:
        # Conditions of every list; the filters of the list can change which rows are visible
        return []

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        raise InvalidInputError(f"{self.model.__name__} has no search")

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        raise InvalidInputError(f"{self.model.__name__} has no filter '{name}'")

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        # Never null: the cursor compares with it. random is for offset and page only, a cursor needs a fixed order
        if name == "id":
            return self.model.id
        if name == RANDOM_SORT:
            return func.random()
        raise InvalidInputError(f"{self.model.__name__} has no sort '{name}'")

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

    async def stream_models(self, statement: Select, batch_size: int) -> AsyncIterator[Entity]:
        # One query on a server side cursor: each loop asks for the next row, nothing is paged
        statement = statement.execution_options(yield_per=batch_size)
        result = await self.session.stream_scalars(statement)
        async for model in result:
            yield model

    # endregion

    # region List

    async def list_models(self, list_filter: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
        # One list of the model. list_filter says which rows and in which order, the same however the list is cut:
        # {search, filters, sort, direction}, all optional. page says how it is cut: {cursor, limit} gives the rows
        # after the cursor and the cursor of the next ones (None at the end), {offset, limit} skips rows, {page,
        # per_page} counts pages from 1. Every answer has the items and how many rows match in all
        filters = list_filter.get("filters") or {}
        sort_name = list_filter.get("sort") or self.DEFAULT_SORT
        direction = read_direction(list_filter.get("direction") or ASCENDING)
        conditions = self.build_list_conditions(list_filter)
        total = await self.count_by_conditions(conditions)

        sort_expression = self.build_sort(sort_name, filters)
        statement = self.build_scroll_query()
        statement = statement.where(*conditions)
        if "offset" in page:
            offset = read_page_number(page["offset"], "offset", 0)
            limit = read_page_number(page.get("limit", DEFAULT_PAGE_SIZE), "limit", 1)
            models = await self.find_page_rows(statement, sort_expression, direction, offset, limit)
            return {
                "items": models,
                "total": total,
            }
        if "page" in page:
            page_number = read_page_number(page["page"], "page", 1)
            per_page = read_page_number(page.get("per_page", DEFAULT_PAGE_SIZE), "per_page", 1)
            offset = (page_number - 1) * per_page
            models = await self.find_page_rows(statement, sort_expression, direction, offset, per_page)
            return {
                "items": models,
                "total": total,
                "page": page_number,
                "last_page": max(1, (total + per_page - 1) // per_page),
            }
        if sort_name == RANDOM_SORT:
            raise InvalidInputError("The random sort has no cursor: cut it by offset or page")
        limit = read_page_number(page.get("limit", DEFAULT_PAGE_SIZE), "limit", 1)
        models, next_cursor = await self.find_rows_after_cursor(statement, sort_expression, direction,
                                                               page.get("cursor"), limit)
        return {
            "items": models,
            "total": total,
            "next_cursor": next_cursor,
        }

    def build_list_conditions(self, list_filter: dict[str, Any]) -> list[ColumnElement[bool]]:
        # Every where of a list in one place: the visible rows, each word of the search and each filter
        filters = list_filter.get("filters") or {}
        conditions = self.build_visible_conditions(filters)
        for word in fold_for_search(list_filter.get("search") or "").split():
            conditions.append(self.build_word_condition(word))
        for name, value in filters.items():
            conditions.append(self.build_filter_condition(name, value))
        return conditions

    async def count_by_conditions(self, conditions: list[ColumnElement[bool]]) -> int:
        statement = select(func.count())
        statement = statement.select_from(self.model)
        statement = statement.where(*conditions)
        return await self.session.scalar(statement)

    def order_rows(self, statement: Select, sort_expression: ColumnElement[Any], direction: str) -> Select:
        # Every sort ends by id, so two rows with the same value keep one order
        if direction == DESCENDING:
            return statement.order_by(sort_expression.desc(), self.model.id.desc())
        return statement.order_by(sort_expression.asc(), self.model.id.asc())

    async def find_page_rows(
        self,
        statement: Select,
        sort_expression: ColumnElement[Any],
        direction: str,
        offset: int,
        limit: int,
    ) -> list[Entity]:
        statement = self.order_rows(statement, sort_expression, direction)
        statement = statement.offset(offset)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_rows_after_cursor(
        self,
        statement: Select,
        sort_expression: ColumnElement[Any],
        direction: str,
        cursor: str | None,
        limit: int,
    ) -> tuple[list[Entity], str | None]:
        statement = statement.add_columns(sort_expression.label("sort_value"))
        if cursor is not None:
            statement = statement.where(self.build_cursor_condition(cursor, sort_expression, direction))
        statement = self.order_rows(statement, sort_expression, direction)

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
        return models, next_cursor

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
            raise InvalidInputError("Invalid cursor") from error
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
