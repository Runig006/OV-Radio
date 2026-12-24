import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.work import PARKED_RUN_AT, Work
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.work_log_tracker import get_work_log_tracker
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# Retry delay: 60 seconds doubled on every attempt, 6 hours at most
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 6 * 3600

# How long the loop waits to look again after it could not look at all: the database down, a wrong setting
LOOP_RETRY_SECONDS = 30


class BasicPipelineWorker:
    # Runs the works of its types, as many at once as it allows but never two of the same playlist; it sleeps on its event
    # until a wake-up, a work that ends or the next due time
    WORK_TYPES: tuple[int, ...] = ()

    # How the settings page calls it
    NAME: str = ""

    # Setting with the attempts a work gets before it gives up
    MAX_ATTEMPTS_KEY: str = ""

    # Setting with the works the worker runs at once
    PARALLEL_KEY: str = ""

    # Setting that holds the pause of the worker, kept across restarts
    PAUSED_KEY: str = ""

    def __init__(self) -> None:
        self.event = asyncio.Event()

        # Works running now, by id, the playlist of each and when it started
        self.running_tasks: dict[int, asyncio.Task] = {}
        self.running_playlist_ids: dict[int, int | None] = {}
        self.running_started_at: dict[int, datetime] = {}

        # A paused worker starts nothing; it is read from the setting when it runs
        self.is_paused = False

    def wake_worker(self) -> None:
        self.event.set()

    async def read_parallel_works(self) -> int:
        return await self.read_setting(self.PARALLEL_KEY)

    # region Loop

    async def run_worker(self) -> None:
        self.is_paused = await self.read_paused()
        # The works still running stop with the worker
        try:
            await self.loop_works()
        finally:
            await self.stop_running_works()

    async def read_paused(self) -> bool:
        # The worker does not start until it knows whether it is paused; while the database does not answer it tries again
        while True:
            try:
                return await self.read_setting(self.PAUSED_KEY)
            except Exception:
                logger.exception(f"The {self.NAME} worker could not read its pause, trying again in {LOOP_RETRY_SECONDS} s")
            await asyncio.sleep(LOOP_RETRY_SECONDS)

    async def loop_works(self) -> None:
        while True:
            # Cleared before looking, so a wake-up or a work that ends meanwhile is not lost
            self.event.clear()
            seconds = None
            if not self.is_paused:
                seconds = await self.start_due_works_or_retry()
            try:
                await asyncio.wait_for(self.event.wait(), timeout=seconds)
            except TimeoutError:
                pass

    async def start_due_works_or_retry(self) -> float | None:
        # A failure while looking (the database down, a lock timeout, a setting with a wrong value) does not end the loop:
        # it is logged and the loop looks again in a while
        try:
            return await self.start_due_works()
        except Exception:
            logger.exception(f"The {self.NAME} worker could not start its works, trying again in {LOOP_RETRY_SECONDS} s")
            return LOOP_RETRY_SECONDS

    async def start_due_works(self) -> float | None:
        # Starts the due works while there are free slots; returns the seconds to the next due one
        parallel_works = await self.read_parallel_works()
        while len(self.running_tasks) < parallel_works and not self.is_paused:
            work = await self.find_next_due_work()
            # The pause can arrive while the database is read: then the work is not started
            if work is None or self.is_paused:
                break
            self.start_work(work)
        if self.is_paused:
            return None
        return await self.find_seconds_to_wait(parallel_works)

    def start_work(self, work: Work) -> None:
        # The front hears of a work that starts and of one that ends, to show what runs
        self.running_playlist_ids[work.id] = work.playlist_id
        self.running_started_at[work.id] = utc_now()
        self.running_tasks[work.id] = asyncio.create_task(self.run_tracked_work(work.id))
        get_ws_hub().publish_change("works", [work.id], [])

    async def run_tracked_work(self, work_id: int) -> None:
        # The slot and the playlist free and the loop looks again when the work ends. What the task logs meanwhile is
        # the last line of the work
        tracker = get_work_log_tracker()
        tracker.track_work(work_id)
        try:
            await self.run_work(work_id)
        except Exception:
            # run_work keeps the failures of the work itself; this is one of the database while reading the work or saving
            # its failure. The row stays as it was and runs again: its slot stays taken a while, so it is not started again
            # at once
            logger.exception(f"Work {work_id} could not be run, trying again in {LOOP_RETRY_SECONDS} s")
            await asyncio.sleep(LOOP_RETRY_SECONDS)
        finally:
            tracker.forget_work(work_id)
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

    # region Pausing

    async def pause_worker(self) -> None:
        # The flag goes first, so the loop starts nothing while the running works stop
        self.is_paused = True
        await self.save_paused(True)
        await self.stop_running_works()
        get_ws_hub().publish_change("works", [], [])
        # Wakes the loop, which now only waits for the event
        self.wake_worker()

    async def resume_worker(self) -> None:
        self.is_paused = False
        await self.save_paused(False)
        get_ws_hub().publish_change("works", [], [])
        self.wake_worker()

    async def save_paused(self, is_paused: bool) -> None:
        async with session_factory() as session:
            setting_service = SettingService(session)
            setting_id = await setting_service.find_id_by_key(self.PAUSED_KEY)
            item = {
                "id": setting_id,
                "value": is_paused,
            }
            await setting_service.save([item])

    async def stop_running_works(self) -> None:
        # The running works are cancelled: their rows stay, with their attempts and run_at, and run again later
        tasks = list(self.running_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # endregion

    # region Running a work

    async def run_work(self, work_id: int) -> None:
        # Each step has its own short session: no transaction stays open while a flow writes
        work = await self.find_work(work_id)
        if work is None:
            return
        try:
            await self.run_due_work(work)
        except ModuleOffError as error:
            await self.park_work(work, str(error))
        except ModuleBlockedError as error:
            # No attempt is spent and nothing is logged here: the module logged its block once
            await self.save_blocked_work(work, error)
        except InvalidRefError as error:
            # A ref no module can read stays wrong until the user changes it: no retries
            logger.error(f"Work {work.id} has a ref that cannot be downloaded: {error}")
            await self.give_up_work(work, str(error), work.attempts + 1)
        except PermanentError as error:
            # Trying again cannot fix it: no retries either
            logger.error(f"Work {work.id} failed for good: {error}")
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

    # region Parking

    async def park_work(self, work: Work, error_text: str) -> None:
        # Its module is switched off: the work waits for it, without spending an attempt
        logger.info(f"Work {work.id} parked: {error_text}")
        item = {
            "id": work.id,
            "last_error": error_text,
            "run_at": PARKED_RUN_AT,
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

    async def unpark_works(self) -> None:
        # A module was switched on: every parked work is due again, and the ones of a module still off park again
        async with session_factory() as session:
            work_service = WorkService(session)
            works = await work_service.find_parked_works(list(self.WORK_TYPES))
            items = []
            for work in works:
                item = {
                    "id": work.id,
                    "run_at": utc_now(),
                }
                items.append(item)
            await work_service.save(items)
        if items:
            self.wake_worker()

    # endregion

    # region Blocked modules

    async def save_blocked_work(self, work: Work, error: ModuleBlockedError) -> None:
        # The account of the work is blocked: the work waits for the block to end, or a little for the work that tests the
        # account, without spending an attempt. It is registered as waiting first so a block removed while it is saved
        # finds it, and its run_at is read again after the save for the same reason
        blocks = get_module_registry().blocks
        blocks.add_waiting_work(error.module_name, error.account_id, work.id)
        run_at = blocks.find_work_run_at(error.module_name, error.account_id)
        await self.save_blocked_run_at(work.id, run_at, str(error))
        latest_run_at = blocks.find_work_run_at(error.module_name, error.account_id)
        if latest_run_at < run_at:
            await self.save_blocked_run_at(work.id, latest_run_at, str(error))

    async def save_blocked_run_at(self, work_id: int, run_at: datetime, error_text: str) -> None:
        item = {
            "id": work_id,
            "last_error": error_text,
            "run_at": run_at,
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

    async def release_blocked_works(self) -> None:
        # The works that wait for a block get the run_at the block has now: due at once when it is gone, the end of the
        # block when it holds. The works that ended or were deleted meanwhile are not saved
        releases = get_module_registry().blocks.take_releases()
        if not releases:
            return
        async with session_factory() as session:
            work_service = WorkService(session)
            for release in releases:
                items = []
                for work in await work_service.find_by_ids(release["work_ids"]):
                    item = {
                        "id": work.id,
                        "run_at": release["run_at"],
                    }
                    items.append(item)
                await work_service.save(items)
        self.wake_worker()

    async def list_module_blocks(self) -> list[dict[str, Any]]:
        # The blocks the front shows on the sheet of the worker; only the worker that downloads has them
        return []

    # endregion

    # region Failures

    def compute_retry_delay_seconds(self, attempts: int) -> int:
        return min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_MAX_SECONDS)

    async def save_work_failure(self, work: Work, error_text: str) -> None:
        attempts = work.attempts + 1
        max_attempts = await self.read_setting(self.MAX_ATTEMPTS_KEY)
        if attempts >= max_attempts:
            await self.give_up_work(work, error_text, attempts)
            return

        delay_seconds = self.compute_retry_delay_seconds(attempts)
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
