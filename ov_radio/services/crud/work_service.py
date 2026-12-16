from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class WorkService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=WorkRepository(session))

    async def find_due_works(self, types: list[int], now: datetime, limit: int) -> list[Work]:
        return await self.repository.find_due_works(types, now, limit)

    async def find_next_run_at(self, types: list[int]) -> datetime | None:
        return await self.repository.find_next_run_at(types)

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        return await self.repository.find_source_work(playlist_id, source_id)
