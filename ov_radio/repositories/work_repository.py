from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work, WorkType
from ov_radio.repositories.basic_repository import BasicRepository


class WorkRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Work)

    async def find_due_works(self, types: list[int], now: datetime, limit: int) -> list[Work]:
        statement = select(Work)
        statement = statement.where(Work.run_at <= now)
        statement = statement.where(Work.type.in_(types))
        statement = statement.order_by(Work.run_at, Work.id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_next_run_at(self, types: list[int]) -> datetime | None:
        statement = select(Work.run_at)
        statement = statement.where(Work.type.in_(types))
        statement = statement.order_by(Work.run_at)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        statement = select(Work)
        statement = statement.where(Work.type == WorkType.SYNC_SOURCE)
        statement = statement.where(Work.playlist_id == playlist_id)
        statement = statement.where(Work.source_id == source_id)
        return await self.session.scalar(statement)
