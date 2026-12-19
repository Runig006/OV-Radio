from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work, WorkType
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class WorkService(BasicCrudService):
    WS_KIND = "works"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=WorkRepository(session))

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int],
                                 skip_playlist_ids: list[int]) -> Work | None:
        return await self.repository.find_next_due_work(types, now, skip_ids, skip_playlist_ids)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int], skip_playlist_ids: list[int]) -> datetime | None:
        return await self.repository.find_next_run_at(types, skip_ids, skip_playlist_ids)

    async def find_parked_works(self, types: list[int]) -> list[Work]:
        return await self.repository.find_parked_works(types)

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        return await self.repository.find_source_work(playlist_id, source_id)

    async def find_download_work(self, work_type: WorkType, payload: dict[str, Any]) -> Work | None:
        # The single download (or redownload) of the same payload, waiting or running
        for work in await self.repository.find_works_by_type(work_type):
            if work.payload == payload:
                return work
        return None

    async def find_waiting_works(self, types: list[int], skip_ids: list[int], limit: int, now: datetime | None = None,
                                 is_due: bool | None = None) -> list[Work]:
        return await self.repository.find_waiting_works(types, skip_ids, limit, now, is_due)

    async def count_waiting_works(self, types: list[int], skip_ids: list[int], now: datetime | None = None,
                                  is_due: bool | None = None) -> int:
        return await self.repository.count_waiting_works(types, skip_ids, now, is_due)
