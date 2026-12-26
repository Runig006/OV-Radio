import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import lock_for_save, session_factory
from ov_radio.models.work import PARKED_RUN_AT, Work
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.logs.work_log_tracker import get_work_log_tracker
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# Retry delay: 60 seconds doubled on every attempt, 6 hours at most
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 6 * 3600

# How long the loop waits to look again after it could not look at all: the database down, a wrong setting
LOOP_RETRY_SECONDS = 30


class BasicPipelineWorker:
    # Runs the works of its types, as many at once as it allows; it sleeps on its event until a wake-up, a work that
    # ends or the next due time. A work gives back its result, or the works it waits for: then it waits without a run_at
    # until the last of them ends, and runs again at the step it saved
    WORK_TYPES: tuple[int, ...] = ()

    # The workers by the types they run, each one set when it is made: a parent wakes the workers of its children, and a
    # child that ends the worker of its parent
    workers_by_type: dict[int, "BasicPipelineWorker"] = {}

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

        # Works running now, by id, and when each one started
        self.running_tasks: dict[int, asyncio.Task] = {}
        self.running_started_at: dict[int, datetime] = {}

        # A paused worker starts nothing; it is read from the setting when it runs
        self.is_paused = False

        for work_type in self.WORK_TYPES:
            BasicPipelineWorker.workers_by_type[work_type] = self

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
        self.running_started_at[work.id] = utc_now()
        self.running_tasks[work.id] = asyncio.create_task(self.run_tracked_work(work.id))
        get_ws_hub().publish_change("works", [work.id], [])

    async def run_tracked_work(self, work_id: int) -> None:
        # The slot frees and the loop looks again when the work ends. What the task logs meanwhile is the last line of
        # the work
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
            del self.running_started_at[work_id]
            get_ws_hub().publish_change("works", [work_id], [])
            self.event.set()

    async def find_next_due_work(self) -> Work | None:
        # The first due work that is not running
        async with session_factory() as session:
            return await WorkService(session).find_next_due_work(list(self.WORK_TYPES), utc_now(),
                                                                 list(self.running_tasks))

    async def find_seconds_to_wait(self, parallel_works: int) -> float | None:
        # With every slot busy only a wake-up or a work that ends frees one
        if len(self.running_tasks) >= parallel_works:
            return None

        async with session_factory() as session:
            next_run_at = await WorkService(session).find_next_run_at(list(self.WORK_TYPES), list(self.running_tasks))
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
            outcome = await self.run_due_work(work)
            await self.save_work_outcome(work, outcome)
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

    async def run_due_work(self, work: Work) -> Any:
        # The result of the work, an object of the result class of its type, or the ChildWorks it waits for
        raise NotImplementedError

    async def save_work_outcome(self, work: Work, outcome: Any) -> None:
        if isinstance(outcome, ChildWorks):
            await self.wait_for_children(work, outcome)
            return
        await self.finish_work(work, outcome.to_payload(), None)

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        if not works:
            return None
        return works[0]

    async def save_work_item_if_present(self, work_id: int, item: dict[str, Any]) -> bool:
        # Saves the item over the row of the work, read locked in the session of the save. False when the work was
        # deleted meanwhile, with its radio, its playlist or its parent: that is logged, not an error
        async with session_factory() as session:
            work_service = WorkService(session)
            if not await work_service.find_locked_by_ids([work_id]):
                await session.commit()
                logger.info(f"Work {work_id} is not there any more, nothing is saved for it")
                return False
            await work_service.save([item])
        return True

    async def read_setting(self, key: str) -> Any:
        async with session_factory() as session:
            return await SettingService(session).get_value(key)

    # endregion

    # region Parents and children

    async def wait_for_children(self, work: Work, child_works: ChildWorks) -> None:
        # The children, due now, and the parent, waiting without a run_at at the step of its payload, in one save, with
        # the parent locked first: one deleted meanwhile has nothing to wait for. The step starts with all its attempts
        if not child_works.works:
            raise ValueError(f"Work {work.id} waits for no children")
        now = utc_now()
        items = []
        child_types = []
        for child in child_works.works:
            item = {
                "type": child["type"],
                "parent_id": work.id,
                "key": child["key"],
                "payload": child["payload"],
                "run_at": now,
            }
            items.append(item)
            child_types.append(child["type"])
        item = {
            "id": work.id,
            "payload": child_works.payload,
            "attempts": 0,
            "last_error": None,
            "run_at": None,
        }
        items.append(item)
        async with session_factory() as session:
            work_service = WorkService(session)
            if not await work_service.find_locked_by_ids([work.id]):
                await session.commit()
                logger.info(f"Work {work.id} asked for children, but it is not there any more")
                return
            await work_service.save(items)
        self.announce_work_state(work)
        self.wake_workers_of_types(child_types)

    async def finish_work(self, work: Work, result_payload: dict[str, Any] | None, error_text: str | None) -> None:
        # The work ended for good and keeps its row with its end, its result and its error, for its parent and the works
        # page: one that ended well has no error, one that failed gives back the result it kept in its payload, if any.
        # The parent wakes when its last child ends, unless it ended already (a child run again after its parent ended):
        # the children are counted holding the lock of the parent, so two children that end at once never both miss it.
        # The works that follow it go in the same save, so an end never loses them. A work whose parent was deleted
        # meanwhile went with it
        parent_type = None
        async with session_factory() as session:
            work_service = WorkService(session)
            locked_ids = [work.id]
            if work.parent_id is not None:
                locked_ids.append(work.parent_id)
            locked_by_id = {}
            for locked in await work_service.find_locked_by_ids(locked_ids):
                locked_by_id[locked.id] = locked
            if work.id not in locked_by_id:
                await session.commit()
                logger.info(f"Work {work.id} ended, but it is not there any more")
                return
            if result_payload is None and error_text is not None:
                result_payload = locked_by_id[work.id].payload.get("result")
            item = {
                "id": work.id,
                "run_at": None,
                "ended_at": utc_now(),
                "result": result_payload,
                "last_error": error_text,
            }
            items = [item]
            parent = locked_by_id.get(work.parent_id)
            if parent is not None and parent.ended_at is None:
                if await work_service.count_open_children(parent.id, work.id) == 0:
                    parent_type = parent.type
                    item = {
                        "id": parent.id,
                        "run_at": utc_now(),
                    }
                    items.append(item)
            items.extend(await self.build_next_works(session, work, result_payload))
            await work_service.save(items)
        self.announce_work_state(work)
        if parent_type is not None:
            self.wake_workers_of_types([parent_type])

    async def build_next_works(self, session: AsyncSession, work: Work,
                               result_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
        # The new works that follow a work that ended, read in the transaction of its end: none, unless the worker of
        # its type has them
        return []

    def wake_workers_of_types(self, work_types: list[int]) -> None:
        for work_type in set(work_types):
            BasicPipelineWorker.workers_by_type[work_type].wake_worker()

    def announce_work_state(self, work: Work) -> None:
        # A worker whose works change what the front shows elsewhere (a radio that discovers) says so here, after the
        # commit
        pass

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
        await self.save_work_item_if_present(work.id, item)

    async def unpark_works(self) -> None:
        # A module was switched on: every parked work is due again, and the ones of a module still off park again. The
        # table is locked before the read, so a work that ends meanwhile is not due again
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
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
        await self.save_work_item_if_present(work_id, item)

    async def release_blocked_works(self) -> None:
        # The works that wait for a block get the run_at the block has now: due at once when it is gone, the end of the
        # block when it holds. They are read locked in the session of the save, so the works that ended, the ones that
        # wait for their children and the ones deleted meanwhile are not saved
        releases = get_module_registry().blocks.take_releases()
        if not releases:
            return
        async with session_factory() as session:
            work_service = WorkService(session)
            for release in releases:
                items = []
                for work in await work_service.find_locked_by_ids(release["work_ids"]):
                    if work.ended_at is not None or work.run_at is None:
                        continue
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
        await self.save_work_item_if_present(work.id, item)

    async def give_up_work(self, work: Work, error_text: str, attempts: int) -> None:
        # Out of attempts: the work ends with its error, which its parent reads, and stays in the log
        logger.error(f"Work {work.id} of type {work.type} failed for good after {attempts} attempts: {error_text}")
        item = {
            "id": work.id,
            "attempts": attempts,
        }
        if await self.save_work_item_if_present(work.id, item):
            await self.finish_work(work, None, error_text)

    # endregion
