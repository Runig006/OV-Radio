from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class WorkService(BasicCrudService):
    WS_KIND = "works"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=WorkRepository(session))

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int]) -> Work | None:
        return await self.repository.find_next_due_work(types, now, skip_ids)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int]) -> datetime | None:
        return await self.repository.find_next_run_at(types, skip_ids)

    async def find_parked_works(self, types: list[int]) -> list[Work]:
        return await self.repository.find_parked_works(types)

    async def find_open_works_by_radio_ids(self, work_type: int, radio_ids: list[int]) -> list[Work]:
        return await self.repository.find_open_works_by_radio_ids(work_type, radio_ids)

    async def find_open_source_work(self, source_id: str, skip_ids: list[int]) -> Work | None:
        return await self.repository.find_open_source_work(source_id, skip_ids)

    async def find_open_work(self, work_type: int, values: dict[str, Any]) -> Work | None:
        # The open work of the type whose payload has those values, to not ask for the same work twice
        for work in await self.repository.find_open_works_by_type(work_type):
            if self.has_payload_values(work, values):
                return work
        return None

    def has_payload_values(self, work: Work, values: dict[str, Any]) -> bool:
        for key, value in values.items():
            if work.payload.get(key) != value:
                return False
        return True

    async def find_song_ids_of_open_works(self, types: list[int]) -> set[int]:
        # The ids of the songs in the payload of the open works of the types; one read per type
        song_ids = set()
        for work_type in types:
            for work in await self.repository.find_open_works_by_type(work_type):
                song_ids.update(work.payload.get("song_ids") or [])
        return song_ids

    async def find_child_works(self, parent_ids: list[int]) -> list[Work]:
        return await self.repository.find_child_works(parent_ids)

    async def count_open_children(self, parent_id: int, skip_id: int) -> int:
        return await self.repository.count_open_children(parent_id, skip_id)

    async def find_waiting_works(self, types: list[int], skip_ids: list[int], limit: int, now: datetime | None = None,
                                 is_due: bool | None = None) -> list[Work]:
        return await self.repository.find_waiting_works(types, skip_ids, limit, now, is_due)

    async def count_waiting_works(self, types: list[int], skip_ids: list[int], now: datetime | None = None,
                                  is_due: bool | None = None) -> int:
        return await self.repository.count_waiting_works(types, skip_ids, now, is_due)
