import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import unittest
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any, Literal
from unittest import mock

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.controllers.http.system.module_controller import ModuleController
from ov_radio.controllers.http.system.setting_controller import SettingController
from ov_radio.controllers.http.system.work_controller import WorkController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules import module_blocks
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.module import Module
from ov_radio.modules.module_blocks import PROBE_WAIT_SECONDS, ModuleBlocks
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.testing.catalog_samples import iterate_no_songs, make_source_form
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.testing.http_test_case import HttpTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

SERVICE_NAME = "service"
SERVICE_TYPE = "service.test"
OTHER_NAME = "local"
OTHER_TYPE = "local.test"
REFUSAL = "The service refuses everything"

MODE_OK = "ok"
MODE_REFUSE = "refuse"
MODE_ERROR = "error"
# The module answers two songs, the second one when the test says so
MODE_SONGS = "songs"

# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5


class FakeClock:
    # The time of the blocks: it moves only when the test says so

    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now = self.now + timedelta(**delta)


class FakeServiceModule(Module):
    # A module whose outside service the test makes refuse, fail or answer; a call may wait for the test
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.mode = MODE_OK
        self.hold: asyncio.Event | None = None
        self.entered: asyncio.Queue = asyncio.Queue()

    async def register_module_settings(self, setting_service: Any) -> None:
        await setting_service.register(self.name + ".cookies", "string", None, {})

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(SERVICE_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        key = source["ref"]["key"]
        self.calls.append(key)
        if self.mode == MODE_SONGS:
            return self.download_two_songs(origin, call.session)
        self.entered.put_nowait(key)
        if self.hold is not None:
            await asyncio.wait_for(self.hold.wait(), TIMEOUT_SECONDS)
        if self.mode == MODE_REFUSE:
            raise ModuleBlockedError(REFUSAL)
        if self.mode == MODE_ERROR:
            raise RuntimeError("fake failure")
        return iterate_no_songs()

    async def download_two_songs(self, origin: int, session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        # A long source: the second song waits for the test
        items = []
        for number in range(2):
            item = {
                "title": f"song {number}",
                "origin": origin,
                "file_status": FileStatus.PENDING,
                "info_status": InfoStatus.PENDING,
            }
            items.append(item)
        songs = await SongService(session).save(items)
        yield songs[0], True
        self.entered.put_nowait("second song")
        await asyncio.wait_for(self.hold.wait(), TIMEOUT_SECONDS)
        yield songs[1], True


class FakeOtherModule(Module):
    # A module of another service: it goes on while the first one is blocked
    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(OTHER_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        self.calls.append(source["ref"]["key"])
        return iterate_no_songs()


class TestBlockedDownloads(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.clock = FakeClock()
        get_module_registry().blocks = ModuleBlocks(self.clock)
        self.blocks = get_module_registry().blocks
        self.error_log = self.enterContext(mock.patch.object(module_blocks.logger, "error"))

        self.service = FakeServiceModule()
        self.other = FakeOtherModule()
        for name, module in ((SERVICE_NAME, self.service), (OTHER_NAME, self.other)):
            loaded = self.add_module(name, module)
            await get_module_registry().start_module(loaded)
        await self.register_settings()
        self.worker = get_download_worker()
        self.addAsyncCleanup(self.stop_works)

    async def stop_works(self) -> None:
        await self.worker.stop_running_works()

    # region Helpers

    async def save_works(self, count: int, source_type: str = SERVICE_TYPE, first: int = 0) -> list[int]:
        items = []
        for number in range(first, first + count):
            item = {
                "type": WorkType.DOWNLOAD,
                "payload": {
                    "source": {
                        "type": source_type,
                        "ref": {
                            "key": f"w{number}",
                        },
                        "options": {},
                    },
                    "origin": SongOrigin.SINGLE_DOWNLOAD,
                    "hint": None,
                    "account_user_id": None,
                },
                "run_at": utc_now(),
            }
            items.append(item)
        async with session_factory() as session:
            works = await WorkService(session).save(items)
        work_ids = []
        for work in works:
            work_ids.append(work.id)
        return work_ids

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        if not works:
            return None
        return works[0]

    async def run_to_the_end(self) -> float | None:
        # Starts what is due and waits for it, again and again, until nothing is due
        seconds = None
        for attempt in range(30):
            seconds = await self.worker.start_due_works()
            tasks = list(self.worker.running_tasks.values())
            if not tasks:
                return seconds
            await asyncio.gather(*tasks)
        raise AssertionError("The worker never ran out of due works")

    async def refuse_with_a_work(self) -> int:
        # One work is refused by the service: the module is blocked for an hour
        self.service.mode = MODE_REFUSE
        work_id = (await self.save_works(1, first=900))[0]
        await self.worker.run_work(work_id)
        self.service.mode = MODE_OK
        return work_id

    # endregion

    async def test_a_refusal_stops_every_other_work_of_the_module(self) -> None:
        # Three works run at once and seven wait in the queue: the three running ones are all that reach the service
        self.service.hold = asyncio.Event()
        self.service.mode = MODE_REFUSE
        work_ids = await self.save_works(10)
        await self.worker.start_due_works()
        for number in range(3):
            await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)
        self.assertEqual(len(self.worker.running_tasks), 3)

        with self.assertNoLogs("ov_radio.workers", level="INFO"):
            self.service.hold.set()
            await asyncio.gather(*list(self.worker.running_tasks.values()))
            seconds = await self.run_to_the_end()

        self.assertEqual(len(self.service.calls), 3)

        # No attempt spent, the error kept, every work waits for the end of the same block
        block = self.blocks.find_block(SERVICE_NAME, None)
        self.assertEqual(block.count, 1)
        self.assertEqual(block.blocked_until, self.clock.now + timedelta(hours=1))
        for work_id in work_ids:
            work = await self.find_work(work_id)
            self.assertEqual(work.attempts, 0)
            self.assertEqual(work.last_error, REFUSAL)
            self.assertEqual(work.run_at, block.blocked_until)
        self.assertEqual(sorted(block.waiting_work_ids), sorted(work_ids))

        # One line of ERROR for the block, and the loop sleeps until the block ends instead of looking again
        self.assertEqual(self.error_log.call_count, 1)
        self.assertGreater(seconds, 3000)

    async def test_another_module_goes_on_while_one_is_blocked(self) -> None:
        await self.refuse_with_a_work()
        other_ids = await self.save_works(2, OTHER_TYPE)
        service_ids = await self.save_works(2, first=10)

        await self.run_to_the_end()

        self.assertEqual(self.other.calls, ["w0", "w1"])
        for work_id in other_ids:
            self.assertIsNotNone((await self.find_work(work_id)).ended_at)
        self.assertEqual(self.service.calls, ["w900"])
        for work_id in service_ids:
            work = await self.find_work(work_id)
            self.assertEqual(work.attempts, 0)

    async def test_a_sync_whose_download_is_refused_waits_for_the_block_with_the_error_in_its_download(self) -> None:
        source = {
            "id": str(uuid.uuid4()),
            "type": SERVICE_TYPE,
            "ref": {"key": "playlist"},
            "options": {},
            "sync_deletes": False,
            "sync_interval_hours": None,
        }
        async with session_factory() as session:
            user = User(name="owner", password="test", permissions=[Permission.LIBRARY_ADD.value, Permission.PLAYLISTS_CREATE.value])
            session.add(user)
            await session.commit()
            item = {
                "users": [{"user_id": user.id, "can_edit": True}],
                "name": "Playlist",
                "public": False,
                "sources": [source],
                "songs": [],
            }
            saved = await PlaylistController().save_models(items=[item], session=session, user=user)
        playlist_id = saved[0]["id"]
        self.service.mode = MODE_REFUSE

        await self.run_due_works()

        # The source is as it was until its sync ends; the download keeps the error and waits for the end of the block
        async with session_factory() as session:
            playlists = await PlaylistController().find_models(ids=[playlist_id], session=session, user=user)
            downloads = await WorkService(session).find_waiting_works([WorkType.DOWNLOAD], [], 10)
            sync = await WorkService(session).find_open_source_work(source["id"], [])
        self.assertIsNone(playlists[0]["sources"][0].get("last_error"))
        self.assertEqual(downloads[0].attempts, 0)
        self.assertEqual(downloads[0].last_error, REFUSAL)
        self.assertEqual(downloads[0].run_at, self.blocks.find_block(SERVICE_NAME, None).blocked_until)
        self.assertIsNone(sync.run_at)

    async def test_the_status_lists_the_blocks_of_the_download_worker_only(self) -> None:
        await self.refuse_with_a_work()

        async with session_factory() as session:
            status = await WorkerStatusService(session).build_status([self.worker])
        blocks = status["workers"][0]["blocks"]

        block = self.blocks.find_block(SERVICE_NAME, None)
        expected = {
            "module": SERVICE_NAME,
            "account_id": None,
            "account_owner": None,
            "error": REFUSAL,
            "blocked_until": block.blocked_until.isoformat(),
            "is_probing": False,
            "waiting_work_ids": sorted(block.waiting_work_ids),
        }
        self.assertEqual(len(block.waiting_work_ids), 1)
        self.assertEqual(blocks, [expected])
        waiting = status["workers"][0]["scheduled"]
        self.assertEqual(waiting[0]["last_error"], REFUSAL)
        self.assertEqual(waiting[0]["attempts"], 0)

    # region The probe

    async def test_a_probe_that_ends_well_lifts_the_block_and_the_waiting_works_are_due(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)
        self.clock.advance(hours=1, minutes=1)
        probe_id = (await self.save_works(1, first=1))[0]

        await self.worker.run_work(probe_id)

        self.assertEqual(self.service.calls, ["w900", "w1"])
        self.assertIsNone(self.blocks.find_block(SERVICE_NAME, None))
        self.assertIsNotNone((await self.find_work(probe_id)).ended_at)
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

    async def test_a_probe_that_is_refused_doubles_the_block_and_moves_the_waiting_works(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)
        self.clock.advance(hours=1, minutes=1)
        self.service.mode = MODE_REFUSE
        probe_id = (await self.save_works(1, first=1))[0]

        await self.worker.run_work(probe_id)

        block = self.blocks.find_block(SERVICE_NAME, None)
        self.assertEqual(block.count, 2)
        self.assertEqual(block.blocked_until, self.clock.now + timedelta(hours=2))
        self.assertIsNone(block.probe_work_id)
        for work_id in (waiting_id, probe_id):
            work = await self.find_work(work_id)
            self.assertEqual(work.attempts, 0)
            self.assertEqual(work.run_at, block.blocked_until)

    async def test_a_probe_that_ends_in_another_error_keeps_the_block_and_frees_the_probe(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)
        self.clock.advance(hours=1, minutes=1)
        self.service.mode = MODE_ERROR
        probe_id = (await self.save_works(1, first=1))[0]

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.worker.run_work(probe_id)

        block = self.blocks.find_block(SERVICE_NAME, None)
        self.assertEqual(block.count, 1)
        self.assertIsNone(block.probe_work_id)
        probe = await self.find_work(probe_id)
        self.assertEqual(probe.attempts, 1)
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

        # The next work can test the module
        self.service.mode = MODE_OK
        await self.worker.run_work(waiting_id)
        self.assertIsNone(self.blocks.find_block(SERVICE_NAME, None))

    async def test_a_probe_that_is_cancelled_frees_the_probe(self) -> None:
        await self.refuse_with_a_work()
        self.clock.advance(hours=1, minutes=1)
        self.service.hold = asyncio.Event()
        probe_id = (await self.save_works(1, first=1))[0]
        task = asyncio.create_task(self.worker.run_work(probe_id))
        await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)
        await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)
        self.assertEqual(self.blocks.find_block(SERVICE_NAME, None).probe_work_id, probe_id)

        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        block = self.blocks.find_block(SERVICE_NAME, None)
        self.assertEqual(block.count, 1)
        self.assertIsNone(block.probe_work_id)
        self.assertIsNotNone(await self.find_work(probe_id))

    async def test_the_works_wait_while_one_tests_the_module(self) -> None:
        await self.refuse_with_a_work()
        self.clock.advance(hours=1, minutes=1)
        self.service.hold = asyncio.Event()
        probe_id = (await self.save_works(1, first=1))[0]
        waiting_id = (await self.save_works(1, first=2))[0]
        probe_task = asyncio.create_task(self.worker.run_work(probe_id))
        await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)
        await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)

        await self.worker.run_work(waiting_id)

        self.assertEqual(self.service.calls, ["w900", "w1"])
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.attempts, 0)
        self.assertEqual(waiting.run_at, self.clock.now + timedelta(seconds=PROBE_WAIT_SECONDS))
        status = await self.worker.list_module_blocks()
        self.assertTrue(status[0]["is_probing"])

        # The probe ends well: the work that waited is due now
        self.service.hold.set()
        await probe_task
        self.assertIsNone(self.blocks.find_block(SERVICE_NAME, None))
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

    async def test_the_first_song_of_a_long_probe_lifts_the_block(self) -> None:
        # The other works do not wait for the whole source
        await self.refuse_with_a_work()
        self.clock.advance(hours=1, minutes=1)
        self.service.mode = MODE_SONGS
        self.service.hold = asyncio.Event()
        while not self.service.entered.empty():
            self.service.entered.get_nowait()
        probe_id = (await self.save_works(1, first=1))[0]
        probe_task = asyncio.create_task(self.worker.run_work(probe_id))
        await asyncio.wait_for(self.service.entered.get(), TIMEOUT_SECONDS)

        self.assertFalse(probe_task.done())
        self.assertIsNone(self.blocks.find_block(SERVICE_NAME, None))

        # A block that comes while the source goes on is not lifted by its end
        self.blocks.register_refusal(SERVICE_NAME, None, 0, REFUSAL)
        self.service.hold.set()
        await probe_task
        self.assertTrue(self.blocks.is_module_blocked(SERVICE_NAME, None))

    # endregion

    # region Removing the block

    async def test_saving_a_setting_of_the_module_removes_its_block(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)
        async with session_factory() as session:
            item = {
                "id": await self.find_setting_id(session, SERVICE_NAME + ".cookies"),
                "value": "new cookies",
            }
            await SettingController().save_models(items=[item], session=session)

        block = self.blocks.find_block(SERVICE_NAME, None)
        self.assertEqual(block.count, 0)
        self.assertEqual(block.blocked_until, self.clock.now)
        self.assertFalse(self.blocks.is_module_blocked(SERVICE_NAME, None))
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

        # It is not open for all: the next work tests the module and the others wait for it
        self.assertTrue(self.blocks.begin_module_call(SERVICE_NAME, None, 1))
        with self.assertRaises(ModuleBlockedError):
            self.blocks.begin_module_call(SERVICE_NAME, None, 2)

    async def test_saving_a_setting_of_another_module_leaves_the_block(self) -> None:
        await self.refuse_with_a_work()
        async with session_factory() as session:
            item = {
                "id": await self.find_setting_id(session, "downloads.parallel_works"),
                "value": 2,
            }
            await SettingController().save_models(items=[item], session=session)

        self.assertEqual(self.blocks.find_block(SERVICE_NAME, None).count, 1)
        self.assertTrue(self.blocks.is_module_blocked(SERVICE_NAME, None))

    async def find_setting_id(self, session: AsyncSession, key: str) -> int:
        return await SettingService(session).find_id_by_key(key)

    async def test_switching_the_module_off_removes_its_block(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)

        async with session_factory() as session:
            await ModuleController().switch_module(name=SERVICE_NAME, is_enabled=False, session=session)

        self.assertEqual(self.blocks.find_block(SERVICE_NAME, None).count, 0)
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

    async def test_restarting_the_module_removes_its_block(self) -> None:
        await self.refuse_with_a_work()
        loaded = get_module_registry().modules_by_name[SERVICE_NAME]

        await get_module_registry().stop_module(loaded)
        await self.refuse_with_a_work()
        await get_module_registry().start_module(loaded)

        self.assertEqual(self.blocks.find_block(SERVICE_NAME, None).count, 0)

    async def test_the_unblock_endpoint_removes_the_block_and_frees_the_waiting_works(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)

        answer = await WorkController().unblock_module(module=SERVICE_NAME, account_id=None)

        self.assertEqual(answer, {"module": SERVICE_NAME, "account_id": None})
        self.assertEqual(self.blocks.find_block(SERVICE_NAME, None).count, 0)
        waiting = await self.find_work(waiting_id)
        self.assertEqual(waiting.run_at, self.clock.now)

    async def test_the_unblock_endpoint_leaves_a_waiting_work_that_ended_meanwhile_as_it_ended(self) -> None:
        await self.refuse_with_a_work()
        waiting_id = (await self.save_works(1))[0]
        await self.worker.run_work(waiting_id)
        ended_at = utc_now()
        item = {
            "id": waiting_id,
            "run_at": None,
            "ended_at": ended_at,
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

        await WorkController().unblock_module(module=SERVICE_NAME, account_id=None)

        ended = await self.find_work(waiting_id)
        self.assertIsNone(ended.run_at)
        self.assertEqual(ended.ended_at, ended_at)

    async def test_the_unblock_endpoint_answers_not_found_for_a_module_that_is_not_blocked(self) -> None:
        with self.assertRaisesRegex(NotFoundError, "is not blocked"):
            await WorkController().unblock_module(module=SERVICE_NAME, account_id=None)
        with self.assertRaisesRegex(NotFoundError, "is not blocked"):
            await WorkController().unblock_module(module="nothing", account_id=None)

    # endregion


class TestUnblockRoute(HttpTestCase):

    async def test_the_route_asks_for_the_permission_of_the_pause(self) -> None:
        get_module_registry().blocks.register_refusal(SERVICE_NAME, None, 1, REFUSAL)
        await self.log_in_with("visitor", [Permission.LIBRARY_VIEW])

        denied = await self.client.post("/works/unblock", json={"module": SERVICE_NAME, "account_id": None})
        denied_pause = await self.client.post("/works/pause", json={"worker": "download", "is_paused": True})

        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied_pause.status_code, 403, denied_pause.text)
        self.assertEqual(get_module_registry().blocks.find_block(SERVICE_NAME, None).count, 1)

        await self.log_in_with("manager", [Permission.USERS_MANAGE])
        allowed = await self.client.post("/works/unblock", json={"module": SERVICE_NAME, "account_id": None})
        missing = await self.client.post("/works/unblock", json={"module": "nothing", "account_id": None})

        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json(), {"module": SERVICE_NAME, "account_id": None})
        self.assertEqual(get_module_registry().blocks.find_block(SERVICE_NAME, None).count, 0)
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(missing.json()["detail"], "Module nothing is not blocked")


if __name__ == "__main__":
    unittest.main()
