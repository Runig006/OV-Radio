from typing import Any

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.database.base import Entity
from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository, check_bool_filter


class SharedRepository(BasicRepository):
    # The repository of a table whose rows are shared with users, to edit or to read, and can be public: playlists and
    # radios. Its model has public and a relation to its users model, which has the user, can_edit and user_name

    def __init__(
        self,
        session: AsyncSession,
        model: type[Entity],
        users_model: type[Entity],
        users_owner: InstrumentedAttribute,
        users_relation: InstrumentedAttribute,
    ):
        super().__init__(session=session, model=model)
        # The rows of who it is shared with, the column of them that points to the shared row, and the relation that loads them
        self.users_model = users_model
        self.users_owner = users_owner
        self.users_relation = users_relation

    async def find_edit_flags(self, row_ids: list[int], user_id: int) -> dict[int, bool]:
        # Of those rows, the ones shared with the user, and whether the user edits each
        statement = select(self.users_owner, self.users_model.can_edit)
        statement = statement.where(self.users_owner.in_(row_ids), self.users_model.user_id == user_id)
        result = await self.session.execute(statement)
        flags = {}
        for row_id, can_edit in result.all():
            flags[row_id] = can_edit
        return flags

    async def find_ids_shared_with(self, user_ids: list[int]) -> list[int]:
        # The rows shared with any of the users, to edit or to read
        statement = select(self.users_owner).distinct()
        statement = statement.where(self.users_model.user_id.in_(user_ids))
        statement = statement.order_by(self.users_owner)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_ids_left_without_editor(self, user_ids: list[int]) -> list[int]:
        # The rows whose editors are all among the users: without them nobody would edit them
        other_editors = select(self.users_owner)
        other_editors = other_editors.where(self.users_model.can_edit.is_(True), self.users_model.user_id.not_in(user_ids))

        statement = select(self.users_owner).distinct()
        statement = statement.where(self.users_model.user_id.in_(user_ids), self.users_model.can_edit.is_(True))
        statement = statement.where(self.users_owner.not_in(other_editors))
        statement = statement.order_by(self.users_owner)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_readers_but(self, row_ids: list[int], user_ids: list[int]) -> list[Entity]:
        # The users that only read the rows, leaving out the given ones
        statement = select(self.users_model)
        statement = statement.where(self.users_owner.in_(row_ids), self.users_model.can_edit.is_(False))
        statement = statement.where(self.users_model.user_id.not_in(user_ids))
        statement = statement.order_by(self.users_model.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_users_loader(self) -> Any:
        # The users it is shared with, each with its name
        user_name = select(User.name)
        user_name = user_name.where(User.id == self.users_model.user_id)
        user_name = user_name.correlate(self.users_model)
        loader = selectinload(self.users_relation)
        return loader.options(with_expression(self.users_model.user_name, user_name.scalar_subquery()))

    def build_shared_ids(self, user_id: Any, can_edit: bool | None) -> Select:
        # The ids of the rows shared with the user; with can_edit, only the ones the user edits or only reads
        statement = select(self.users_owner)
        statement = statement.where(self.users_model.user_id == user_id)
        if can_edit is not None:
            statement = statement.where(self.users_model.can_edit.is_(can_edit))
        return statement

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "member_id":
            return self.model.id.in_(self.build_shared_ids(value, None))
        if name == "editor_id":
            return self.model.id.in_(self.build_shared_ids(value, True))
        if name == "reader_id":
            return self.model.id.in_(self.build_shared_ids(value, False))
        if name == "not_member_id":
            return self.model.id.not_in(self.build_shared_ids(value, None))
        if name == "public":
            return self.model.public.is_(check_bool_filter(name, value))
        if name == "visible_to_user_id":
            # The rows shared with the user and the public ones of everybody
            return or_(self.model.id.in_(self.build_shared_ids(value, None)), self.model.public.is_(True))
        return super().build_filter_condition(name, value)
