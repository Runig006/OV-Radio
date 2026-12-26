from typing import Any

from sqlalchemy import and_, case, func, literal, or_, select, union
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.database.base import Entity
from ov_radio.database.searchable_aliases import ALIAS_SEPARATOR
from ov_radio.models.not_duplicate import NotDuplicate
from ov_radio.repositories.basic_repository import DEFAULT_PAGE_SIZE, BasicRepository, read_page_number


class MergeableRepository(BasicRepository):
    # The repository of a table whose rows can be merged and looked for duplicates: songs, artists, albums and genres.
    # Its deleted rows take their not duplicate pairs with them

    # region Delete

    async def delete_models_by_ids(self, ids: list[int]) -> None:
        await self.delete_not_duplicates_of(ids)
        await super().delete_models_by_ids(ids)

    async def delete_not_duplicates_of(self, ids: list[int]) -> None:
        # The pairs of deleted rows go with them: SQLite may give their ids to new rows
        statement = select(NotDuplicate)
        statement = statement.where(NotDuplicate.kind == self.model.__tablename__)
        statement = statement.where(or_(NotDuplicate.first_id.in_(ids), NotDuplicate.second_id.in_(ids)))
        statement = statement.order_by(NotDuplicate.id)
        result = await self.session.scalars(statement)
        for pair in result.all():
            await self.session.delete(pair)

    # endregion

    # region Duplicates

    # The folded column the duplicates are found by: two rows with the same value, or one whose aliases have the value of
    # the other, are a pair
    DUPLICATE_COLUMN: str = "name_searchable"

    async def list_duplicate_pairs(self, page: dict[str, Any]) -> dict[str, Any]:
        # The pairs (lower id first) that look like the same row, but the ones the user said are not; page is {offset,
        # limit}. Answers {pairs: [(first_id, second_id)], total}
        offset = read_page_number(page.get("offset", 0), "offset", 0)
        limit = read_page_number(page.get("limit", DEFAULT_PAGE_SIZE), "limit", 1)
        pairs = self.build_duplicate_pairs().subquery()

        not_duplicate = select(NotDuplicate.id).where(
            NotDuplicate.kind == self.model.__tablename__,
            NotDuplicate.first_id == pairs.c.first_id,
            NotDuplicate.second_id == pairs.c.second_id,
        )
        conditions = [~not_duplicate.exists()]

        total = await self.session.scalar(select(func.count()).select_from(pairs).where(*conditions))
        statement = select(pairs.c.first_id, pairs.c.second_id).where(*conditions)
        statement = statement.order_by(pairs.c.first_id, pairs.c.second_id).offset(offset).limit(limit)
        rows = (await self.session.execute(statement)).all()
        return {
            "pairs": [(row.first_id, row.second_id) for row in rows],
            "total": total,
        }

    def build_duplicate_pairs(self) -> Any:
        # Same value, by its index; or the value of one inside the aliases of the other, only among the rows that have
        # aliases. A union, so a pair found both ways is one
        first = aliased(self.model, name="first_row")
        second = aliased(self.model, name="second_row")
        first_value = getattr(first, self.DUPLICATE_COLUMN)
        second_value = getattr(second, self.DUPLICATE_COLUMN)

        same_value = select(first.id.label("first_id"), second.id.label("second_id"))
        same_value = same_value.join(second, and_(second_value == first_value, second.id > first.id))
        same_value = same_value.where(*self.build_duplicate_conditions(first, second))

        # first has the aliases here, the pair is ordered by id afterwards
        alias_value = literal(ALIAS_SEPARATOR) + second_value + literal(ALIAS_SEPARATOR)
        in_aliases = select(
            case((first.id < second.id, first.id), else_=second.id).label("first_id"),
            case((first.id < second.id, second.id), else_=first.id).label("second_id"),
        )
        in_aliases = in_aliases.join(second, second.id != first.id)
        in_aliases = in_aliases.where(first.aliases_searchable != "")
        in_aliases = in_aliases.where(first.aliases_searchable.contains(alias_value))
        in_aliases = in_aliases.where(*self.build_duplicate_conditions(first, second))
        return union(same_value, in_aliases)

    def build_duplicate_conditions(self, first: Any, second: Any) -> list[ColumnElement[bool]]:
        # What else two rows need to be a pair; each repository adds its own
        return []

    # endregion

    # region Merge

    async def move_children(self, child_model: type[Entity], owner_column: str, from_ids: list[int], to_id: int,
                            key_column: str | tuple[str, ...], keeps_primary: bool = False,
                            appends_sort: bool = False) -> list[Any]:
        # The children of the from rows go to the to row, all read in one query and moved through the session objects,
        # so the change tracker sees them. A child whose key (the other side of a link, the triple of an external id)
        # the to row already has is dropped. keeps_primary: a moved link stays primary, and a dropped primary one makes
        # the kept one primary; else a moved link is never primary. appends_sort: the moved ones go after the ones the
        # to row has. Answers the keys of the moved and dropped children, in their order
        owner = getattr(child_model, owner_column)
        statement = select(child_model)
        statement = statement.where(owner.in_([to_id] + from_ids))
        statement = statement.order_by(child_model.id)
        children = list((await self.session.scalars(statement)).all())

        kept_by_key = {}
        last_sort = -1
        for child in children:
            if getattr(child, owner_column) == to_id:
                kept_by_key[self.read_child_key(child, key_column)] = child
                if appends_sort:
                    last_sort = max(last_sort, child.sort)

        keys = []
        for child in children:
            if getattr(child, owner_column) == to_id:
                continue
            key = self.read_child_key(child, key_column)
            keys.append(key)
            if key in kept_by_key:
                if keeps_primary and child.is_primary:
                    kept_by_key[key].is_primary = True
                await self.session.delete(child)
                continue
            setattr(child, owner_column, to_id)
            if not keeps_primary and hasattr(child, "is_primary"):
                child.is_primary = False
            if appends_sort:
                last_sort = last_sort + 1
                child.sort = last_sort
            kept_by_key[key] = child
        await self.session.flush()
        return keys

    def read_child_key(self, child: Entity, key_column: str | tuple[str, ...]) -> Any:
        if isinstance(key_column, str):
            return getattr(child, key_column)
        values = []
        for column in key_column:
            values.append(getattr(child, column))
        return tuple(values)

    async def move_not_duplicates(self, from_ids: list[int], to_id: int) -> None:
        # The pairs the user said are not the same follow the merged rows to the one that stays; a pair left with one
        # row, or the same as another pair, goes
        kind = self.model.__tablename__
        row_ids = [to_id] + from_ids
        statement = select(NotDuplicate)
        statement = statement.where(NotDuplicate.kind == kind)
        statement = statement.where(or_(NotDuplicate.first_id.in_(row_ids), NotDuplicate.second_id.in_(row_ids)))
        statement = statement.order_by(NotDuplicate.id)
        pairs = list((await self.session.scalars(statement)).all())

        # Pairs that already have the row that stays are seen first, so a moved one that becomes the same goes
        pairs.sort(key=lambda pair: (pair.first_id in from_ids or pair.second_id in from_ids, pair.id))
        seen = set()
        for pair in pairs:
            first_id = to_id if pair.first_id in from_ids else pair.first_id
            second_id = to_id if pair.second_id in from_ids else pair.second_id
            first_id, second_id = min(first_id, second_id), max(first_id, second_id)
            if first_id == second_id or (first_id, second_id) in seen:
                await self.session.delete(pair)
                continue
            seen.add((first_id, second_id))
            pair.first_id = first_id
            pair.second_id = second_id
        await self.session.flush()

    # endregion
