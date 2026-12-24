from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work, WorkType
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class WorkService(BasicCrudService):
    WS_KIND = "works"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=WorkRepository(session))

    async def save(self, items: list[dict[str, Any]]) -> list[Work]:
        works = await super().save(items)
        self.announce_radios(works)
        return works

    async def delete(self, ids: list[int]) -> None:
        works = await self.repository.find_models_by_ids(ids)
        await super().delete(ids)
        self.announce_radios(works)

    def announce_radios(self, works: list[Work]) -> None:
        # A radio says whether it has works waiting or running, so it changes with them. Always after the commit
        radio_ids = set()
        for work in works:
            if work.radio_id is not None:
                radio_ids.add(work.radio_id)
        if radio_ids:
            get_ws_hub().publish_change("radios", sorted(radio_ids), [])

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int],
                                 skip_playlist_ids: list[int]) -> Work | None:
        return await self.repository.find_next_due_work(types, now, skip_ids, skip_playlist_ids)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int], skip_playlist_ids: list[int]) -> datetime | None:
        return await self.repository.find_next_run_at(types, skip_ids, skip_playlist_ids)

    async def find_parked_works(self, types: list[int]) -> list[Work]:
        return await self.repository.find_parked_works(types)

    async def find_works_by_radio_ids(self, radio_ids: list[int]) -> list[Work]:
        return await self.repository.find_works_by_radio_ids(radio_ids)

    async def find_source_work(self, playlist_id: int, source_id: str) -> Work | None:
        return await self.repository.find_source_work(playlist_id, source_id)

    async def find_download_work(self, work_type: WorkType, payload: dict[str, Any]) -> Work | None:
        # The single download of the same payload, waiting or running
        for work in await self.repository.find_works_by_type(work_type):
            if work.payload == payload:
                return work
        return None

    async def find_song_ids_of_type(self, work_type: WorkType) -> set[int]:
        # The ids of the songs in the payload of the works of the type, waiting or running; one read
        song_ids = set()
        for work in await self.repository.find_works_by_type(work_type):
            song_ids.update(work.payload["song_ids"])
        return song_ids

    async def find_waiting_works(self, types: list[int], skip_ids: list[int], limit: int, now: datetime | None = None,
                                 is_due: bool | None = None) -> list[Work]:
        return await self.repository.find_waiting_works(types, skip_ids, limit, now, is_due)

    async def count_waiting_works(self, types: list[int], skip_ids: list[int], now: datetime | None = None,
                                  is_due: bool | None = None) -> int:
        return await self.repository.count_waiting_works(types, skip_ids, now, is_due)
