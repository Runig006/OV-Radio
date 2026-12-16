from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class WorkService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=WorkRepository(session))

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int],
                                 skip_playlist_ids: list[int]) -> Work | None:
        return await self.repository.find_next_due_work(types, now, skip_ids, skip_playlist_ids)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int], skip_playlist_ids: list[int]) -> datetime | None:
        return await self.repository.find_next_run_at(types, skip_ids, skip_playlist_ids)

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        return await self.repository.find_source_work(playlist_id, source_id)
