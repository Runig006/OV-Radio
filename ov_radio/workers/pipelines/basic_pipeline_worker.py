import asyncio
import logging
from datetime import timedelta
from typing import Any

from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.work import Work
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.files.file_service import FileService

logger = logging.getLogger(__name__)

# Works read at a time
DUE_WORKS_LIMIT = 10

# Retry delay: 60 seconds doubled on every attempt, 6 hours at most
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 6 * 3600


class BasicPipelineWorker:
    # Runs the works of its types one at a time; with nothing due it sleeps on its event until a wake-up or the next due time
    WORK_TYPES: tuple[int, ...] = ()

    # Setting with the attempts a work gets before it gives up
    MAX_ATTEMPTS_KEY: str = ""

    def __init__(self, file_service: FileService) -> None:
        self.file_service = file_service
        self.event = asyncio.Event()

    def wake_worker(self) -> None:
        self.event.set()

    # region Loop

    async def run_worker(self) -> None:
        while True:
            # Cleared before looking, so a wake-up that arrives while a work runs is not lost
            self.event.clear()
            work_ids = await self.find_due_work_ids()
            for work_id in work_ids:
                await self.run_work(work_id)
            if work_ids:
                continue

            # Nothing due: wait for a wake-up, or for the next due time
            seconds = await self.find_seconds_to_next_work()
            try:
                await asyncio.wait_for(self.event.wait(), timeout=seconds)
            except TimeoutError:
                pass

    async def find_due_work_ids(self) -> list[int]:
        async with session_factory() as session:
            works = await WorkService(session).find_due_works(list(self.WORK_TYPES), utc_now(), DUE_WORKS_LIMIT)
        return [work.id for work in works]

    async def find_seconds_to_next_work(self) -> float | None:
        async with session_factory() as session:
            next_run_at = await WorkService(session).find_next_run_at(list(self.WORK_TYPES))
        if next_run_at is None:
            return None
        return max((next_run_at - utc_now()).total_seconds(), 0)

    # endregion

    # region Running a work

    async def run_work(self, work_id: int) -> None:
        # Each step has its own short session: no transaction stays open while a flow writes
        work = await self.find_work(work_id)
        if work is None:
            return
        try:
            await self.run_due_work(work)
        except Exception as error:
            logger.exception(f"Work {work.id} failed")
            await self.save_work_failure(work, str(error))

    async def run_due_work(self, work: Work) -> None:
        raise NotImplementedError

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        if not works:
            return None
        return works[0]

    async def read_setting(self, key: str) -> Any:
        async with session_factory() as session:
            return await SettingService(session).get_value(key)

    async def delete_work(self, work_id: int) -> None:
        async with session_factory() as session:
            await WorkService(session).delete([work_id])

    # endregion

    # region Failures

    async def save_work_failure(self, work: Work, error_text: str) -> None:
        attempts = work.attempts + 1
        max_attempts = await self.read_setting(self.MAX_ATTEMPTS_KEY)
        if attempts >= max_attempts:
            await self.give_up_work(work, error_text, attempts)
            return

        delay_seconds = min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_MAX_SECONDS)
        item = {
            "id": work.id,
            "attempts": attempts,
            "last_error": error_text,
            "run_at": utc_now() + timedelta(seconds=delay_seconds),
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

    async def give_up_work(self, work: Work, error_text: str, attempts: int) -> None:
        # Out of attempts: the work is dropped and the error logged
        logger.error(f"Work {work.id} of type {work.type} dropped after {attempts} attempts: {error_text}")
        await self.delete_work(work.id)

    # endregion
