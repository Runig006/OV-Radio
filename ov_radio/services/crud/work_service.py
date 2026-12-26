from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import Work
from ov_radio.repositories.work_repository import WorkRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService

# Works deleted per batch when the ones of a radio or a playlist go with it
DELETE_BATCH_SIZE = 500

# The keys of a payload that name the user whose accounts the work uses: the suggest of a discover has its own
PAYLOAD_ACCOUNT_USER_KEYS = ["account_user_id", "suggest_account_user_id"]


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

    async def delete_works_by_payload_ids(self, types: list[int], payload_key: str, ids: list[int]) -> None:
        # The works of the types, ended or not, whose payload_key is one of the ids, in batches; their children go with
        # them. The radios and playlists keep no foreign key in the works, only their id in the payload
        while True:
            work_ids = await self.repository.find_work_ids_by_payload_ids(types, payload_key, ids, DELETE_BATCH_SIZE)
            if not work_ids:
                return
            await self.delete(work_ids)

    async def clear_account_users(self, user_ids: list[int]) -> None:
        # The works, ended or not, that name one of the users in their payload for their accounts lose that user, in
        # batches by id, so the walk ends whatever a payload holds: the payloads keep only the id, so a user deleted
        # would leave a dead one, which a new user may get
        last_id = 0
        while True:
            works = await self.repository.find_works_by_payload_user_ids(PAYLOAD_ACCOUNT_USER_KEYS, user_ids, last_id,
                                                                         DELETE_BATCH_SIZE)
            if not works:
                return
            last_id = works[-1].id
            items = []
            for work in works:
                payload = dict(work.payload)
                for payload_key in PAYLOAD_ACCOUNT_USER_KEYS:
                    if payload.get(payload_key) in user_ids:
                        payload[payload_key] = None
                item = {
                    "id": work.id,
                    "payload": payload,
                }
                items.append(item)
            await self.save(items)

    async def find_open_work(self, work_type: int, values: dict[str, Any]) -> Work | None:
        # The open work of the type whose payload has those values, to not ask for the same work twice. The radio and
        # the type of the source are compared in the query, the rest of the values here. The works are read to the end
        # so the cursor closes
        radio_id = values.get("radio_id")
        source_type = None
        if values.get("source") is not None:
            source_type = values["source"]["type"]
        found = None
        async for work in self.repository.stream_open_works([work_type], radio_id, source_type):
            if found is None and self.has_payload_values(work, values):
                found = work
        return found

    def has_payload_values(self, work: Work, values: dict[str, Any]) -> bool:
        for key, value in values.items():
            if work.payload.get(key) != value:
                return False
        return True

    async def find_song_ids_of_open_works(self, types: list[int]) -> set[int]:
        # The ids of the songs in the payload of the open works of the types, read in batches
        song_ids = set()
        async for work in self.repository.stream_open_works(types, None, None):
            song_ids.update(work.payload.get("song_ids") or [])
        return song_ids

    async def find_child_works(self, parent_ids: list[int]) -> list[Work]:
        return await self.repository.find_child_works(parent_ids)

    async def count_open_children(self, parent_id: int, skip_id: int) -> int:
        return await self.repository.count_open_children(parent_id, skip_id)

    async def find_waiting_works(self, types: list[int], skip_ids: list[int], limit: int, now: datetime | None = None,
                                 is_due: bool | None = None) -> list[Work]:
        return await self.repository.find_waiting_works(types, skip_ids, limit, now, is_due)

    async def find_works_waiting_for_children(self, types: list[int], limit: int) -> list[Work]:
        return await self.repository.find_works_waiting_for_children(types, limit)

    async def count_works_waiting_for_children(self, types: list[int]) -> int:
        return await self.repository.count_works_waiting_for_children(types)

    async def count_waiting_works(self, types: list[int], skip_ids: list[int], now: datetime | None = None,
                                  is_due: bool | None = None) -> int:
        return await self.repository.count_waiting_works(types, skip_ids, now, is_due)
