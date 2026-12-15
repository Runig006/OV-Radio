from collections.abc import AsyncIterator

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database import begin_immediate
from ov_radio.models.base import Entity


class BasicRepository:
    def __init__(self, session: AsyncSession, model: type[Entity]):
        self.session = session
        self.model = model

    # region Query builders

    def get_column_names(self) -> list[str]:
        return list(self.model.__table__.columns.keys())

    def build_list_query(self) -> Select:
        statement = select(self.model)
        statement = statement.order_by(self.model.id)
        return statement

    def build_detail_query(self) -> Select:
        # Each repository adds the relations its detail loads
        return select(self.model)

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
