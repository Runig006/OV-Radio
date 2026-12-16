import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.work import Work
from ov_radio.modules.invalid_ref_error import InvalidRefError
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# Retry delay: 60 seconds doubled on every attempt, 6 hours at most
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 6 * 3600


class BasicPipelineWorker:
    # Runs the works of its types, as many at once as it allows but never two of the same playlist; it sleeps on its event
    # until a wake-up, a work that ends or the next due time
    WORK_TYPES: tuple[int, ...] = ()

    # How the settings page calls it
    NAME: str = ""

    # Setting with the attempts a work gets before it gives up
    MAX_ATTEMPTS_KEY: str = ""

    def __init__(self) -> None:
        self.event = asyncio.Event()

        # Works running now, by id, the playlist of each and when it started
        self.running_tasks: dict[int, asyncio.Task] = {}
        self.running_playlist_ids: dict[int, int | None] = {}
        self.running_started_at: dict[int, datetime] = {}

    def wake_worker(self) -> None:
        self.event.set()

    async def read_parallel_works(self) -> int:
        return 1

    # region Loop

    async def run_worker(self) -> None:
        # The works still running stop with the worker
        try:
            await self.loop_works()
        finally:
            tasks = list(self.running_tasks.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def loop_works(self) -> None:
        while True:
            # Cleared before looking, so a wake-up or a work that ends meanwhile is not lost
            self.event.clear()
            parallel_works = await self.read_parallel_works()
            while len(self.running_tasks) < parallel_works:
                work = await self.find_next_due_work()
                if work is None:
                    break
                self.start_work(work)

            seconds = await self.find_seconds_to_wait(parallel_works)
            try:
                await asyncio.wait_for(self.event.wait(), timeout=seconds)
            except TimeoutError:
                pass

    def start_work(self, work: Work) -> None:
        # The front hears of a work that starts and of one that ends, to show what runs
        self.running_playlist_ids[work.id] = work.playlist_id
        self.running_started_at[work.id] = utc_now()
        self.running_tasks[work.id] = asyncio.create_task(self.run_tracked_work(work.id))
        get_ws_hub().publish_change("works", [work.id], [])

    async def run_tracked_work(self, work_id: int) -> None:
        # The slot and the playlist free and the loop looks again when the work ends
        try:
            await self.run_work(work_id)
        finally:
            del self.running_tasks[work_id]
            del self.running_playlist_ids[work_id]
            del self.running_started_at[work_id]
            get_ws_hub().publish_change("works", [work_id], [])
            self.event.set()

    def list_busy_playlist_ids(self) -> list[int]:
        playlist_ids = []
        for playlist_id in self.running_playlist_ids.values():
            if playlist_id is not None:
                playlist_ids.append(playlist_id)
        return playlist_ids

    async def find_next_due_work(self) -> Work | None:
        # The first due work that is not running and whose playlist has nothing running
        async with session_factory() as session:
            return await WorkService(session).find_next_due_work(list(self.WORK_TYPES), utc_now(),
                                                                 list(self.running_tasks), self.list_busy_playlist_ids())

    async def find_seconds_to_wait(self, parallel_works: int) -> float | None:
        # With every slot busy only a wake-up or a work that ends frees one
        if len(self.running_tasks) >= parallel_works:
            return None

        async with session_factory() as session:
            next_run_at = await WorkService(session).find_next_run_at(list(self.WORK_TYPES), list(self.running_tasks),
                                                                      self.list_busy_playlist_ids())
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
        except InvalidRefError as error:
            # A ref no module can read stays wrong until the user changes it: no retries
            logger.error(f"Work {work.id} has a ref that cannot be downloaded: {error}")
            await self.give_up_work(work, str(error), work.attempts + 1)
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
