from datetime import datetime

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.repositories.basic_repository import BasicRepository


class WorkRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Work)

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int],
                                 skip_playlist_ids: list[int]) -> Work | None:
        statement = select(Work)
        statement = statement.where(Work.run_at <= now)
        statement = self.filter_runnable_works(statement, types, skip_ids, skip_playlist_ids)
        statement = statement.order_by(Work.run_at, Work.id)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int], skip_playlist_ids: list[int]) -> datetime | None:
        # A parked work has no time: only switching its module on wakes it
        statement = select(Work.run_at)
        statement = statement.where(Work.run_at < PARKED_RUN_AT)
        statement = self.filter_runnable_works(statement, types, skip_ids, skip_playlist_ids)
        statement = statement.order_by(Work.run_at)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    def filter_runnable_works(self, statement: Select, types: list[int], skip_ids: list[int],
                              skip_playlist_ids: list[int]) -> Select:
        # Works of the types that are not running, with no playlist or a playlist with nothing running
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.id.not_in(skip_ids))
        statement = statement.where(or_(Work.playlist_id.is_(None), Work.playlist_id.not_in(skip_playlist_ids)))
        return statement

    async def find_waiting_works(self, types: list[int], skip_ids: list[int], limit: int, now: datetime | None = None,
                                 is_due: bool | None = None) -> list[Work]:
        # The works of the types that are not running, the next to run first
        statement = select(Work)
        statement = self.filter_waiting_works(statement, types, skip_ids, now, is_due)
        statement = statement.order_by(Work.run_at, Work.id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def count_waiting_works(self, types: list[int], skip_ids: list[int], now: datetime | None = None,
                                  is_due: bool | None = None) -> int:
        statement = select(func.count(Work.id))
        statement = self.filter_waiting_works(statement, types, skip_ids, now, is_due)
        return await self.session.scalar(statement)

    def filter_waiting_works(self, statement: Select, types: list[int], skip_ids: list[int], now: datetime | None,
                             is_due: bool | None) -> Select:
        # Works of the types that are not running; is_due True keeps the ones due at now, False the ones still to come,
        # None all of them
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.id.not_in(skip_ids))
        if is_due is True:
            statement = statement.where(Work.run_at <= now)
        elif is_due is False:
            statement = statement.where(Work.run_at > now)
        return statement

    async def find_parked_works(self, types: list[int]) -> list[Work]:
        statement = select(Work)
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.run_at >= PARKED_RUN_AT)
        statement = statement.order_by(Work.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_works_by_type(self, work_type: int) -> list[Work]:
        statement = select(Work)
        statement = statement.where(Work.type == work_type)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_works_by_radio_ids(self, radio_ids: list[int]) -> list[Work]:
        # The works of the radios, waiting or running
        statement = select(Work)
        statement = statement.where(Work.radio_id.in_(radio_ids))
        statement = statement.order_by(Work.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        statement = select(Work)
        statement = statement.where(Work.type == WorkType.SYNC_SOURCE)
        statement = statement.where(Work.playlist_id == playlist_id)
        statement = statement.where(Work.source_id == source_id)
        return await self.session.scalar(statement)
