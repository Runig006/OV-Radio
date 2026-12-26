from collections.abc import AsyncIterator
from datetime import datetime

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.repositories.basic_repository import BasicRepository

# Works read per batch when the open ones are walked
OPEN_WORKS_BATCH_SIZE = 100


class WorkRepository(BasicRepository):
    # A work is open until it ends for good and gets its ended_at; an open one with a run_at waits for its time, one
    # without it waits for its children

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Work)

    async def find_next_due_work(self, types: list[int], now: datetime, skip_ids: list[int]) -> Work | None:
        statement = select(Work)
        statement = statement.where(Work.run_at <= now)
        statement = self.filter_runnable_works(statement, types, skip_ids)
        statement = statement.order_by(Work.run_at, Work.id)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    async def find_next_run_at(self, types: list[int], skip_ids: list[int]) -> datetime | None:
        # A parked work has no time: only switching its module on wakes it
        statement = select(Work.run_at)
        statement = statement.where(Work.run_at < PARKED_RUN_AT)
        statement = self.filter_runnable_works(statement, types, skip_ids)
        statement = statement.order_by(Work.run_at)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    def filter_runnable_works(self, statement: Select, types: list[int], skip_ids: list[int]) -> Select:
        # Works of the types that are not running
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.id.not_in(skip_ids))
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
        # Works of the types that wait for their time and are not running; is_due True keeps the ones due at now, False
        # the ones still to come, None all of them
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.id.not_in(skip_ids))
        statement = statement.where(Work.run_at.is_not(None))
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

    def stream_open_works(self, types: list[int], radio_id: int | None,
                          source_type: str | None) -> AsyncIterator[Work]:
        # The open works of the types in batches, the first made first; the radio of the payload and the type of its
        # source are compared in the query when given, what else is compared is left to the caller
        statement = select(Work)
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.ended_at.is_(None))
        if radio_id is not None:
            statement = statement.where(Work.payload["radio_id"].as_integer() == radio_id)
        if source_type is not None:
            statement = statement.where(Work.payload["source"]["type"].as_string() == source_type)
        statement = statement.order_by(Work.id)
        return self.stream_models(statement, OPEN_WORKS_BATCH_SIZE)

    async def find_work_ids_by_payload_ids(self, types: list[int], payload_key: str, ids: list[int],
                                           limit: int) -> list[int]:
        # The works of the types, ended or not, whose payload_key is one of the ids: the ones of a radio or a playlist
        # that is not there any more
        statement = select(Work.id)
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.payload[payload_key].as_integer().in_(ids))
        statement = statement.order_by(Work.id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_works_by_payload_user_ids(self, payload_keys: list[str], user_ids: list[int], after_id: int,
                                              limit: int) -> list[Work]:
        # The works after after_id, ended or not, whose payload has any of the keys set to one of the users
        conditions = []
        for payload_key in payload_keys:
            conditions.append(Work.payload[payload_key].as_integer().in_(user_ids))
        statement = select(Work)
        statement = statement.where(or_(*conditions))
        statement = statement.where(Work.id > after_id)
        statement = statement.order_by(Work.id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_open_works_by_radio_ids(self, work_type: int, radio_ids: list[int]) -> list[Work]:
        # The works of the type of those radios, by the radio_id of their payload
        statement = select(Work)
        statement = statement.where(Work.type == work_type)
        statement = statement.where(Work.payload["radio_id"].as_integer().in_(radio_ids))
        statement = statement.where(Work.ended_at.is_(None))
        statement = statement.order_by(Work.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_open_source_work(self, source_id: str, skip_ids: list[int]) -> Work | None:
        statement = select(Work)
        statement = statement.where(Work.type == WorkType.SYNC_SOURCE)
        statement = statement.where(Work.source_id == source_id)
        statement = statement.where(Work.id.not_in(skip_ids))
        statement = statement.where(Work.ended_at.is_(None))
        statement = statement.order_by(Work.id)
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    async def find_works_waiting_for_children(self, types: list[int], limit: int) -> list[Work]:
        # The open works of the types that wait for their children, with no run_at, the oldest first
        statement = select(Work)
        statement = self.filter_works_waiting_for_children(statement, types)
        statement = statement.order_by(Work.id)
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def count_works_waiting_for_children(self, types: list[int]) -> int:
        statement = select(func.count(Work.id))
        statement = self.filter_works_waiting_for_children(statement, types)
        return await self.session.scalar(statement)

    def filter_works_waiting_for_children(self, statement: Select, types: list[int]) -> Select:
        statement = statement.where(Work.type.in_(types))
        statement = statement.where(Work.run_at.is_(None))
        statement = statement.where(Work.ended_at.is_(None))
        return statement

    async def find_child_works(self, parent_ids: list[int]) -> list[Work]:
        # The children of the parents, in the order they were made
        statement = select(Work)
        statement = statement.where(Work.parent_id.in_(parent_ids))
        statement = statement.order_by(Work.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def count_open_children(self, parent_id: int, skip_id: int) -> int:
        statement = select(func.count(Work.id))
        statement = statement.where(Work.parent_id == parent_id)
        statement = statement.where(Work.id != skip_id)
        statement = statement.where(Work.ended_at.is_(None))
        return await self.session.scalar(statement)
