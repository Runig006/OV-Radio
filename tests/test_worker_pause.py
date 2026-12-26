import asyncio
import unittest
from typing import Any

from ov_radio.testing.database_test_case import DatabaseTestCase

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.system.work_controller import WorkController
from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.workers.pipelines.discover_worker import DiscoverWorker
from ov_radio.workers.pipelines.download_worker import DownloadWorker
from ov_radio.workers.pipelines.find_worker import FindWorker
from ov_radio.workers.pipelines.meta_worker import MetaWorker
from ov_radio.workers.pipelines.suggest_worker import SuggestWorker

FAKE_NAME = "fakepause"
FAKE_PRIORITY = 10
# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5


class SignalingEvent(asyncio.Event):
    # Tells the test each time the loop of a worker goes to sleep, so the test does not need to sleep
    def __init__(self, waiting: asyncio.Event) -> None:
        super().__init__()
        self.waiting = waiting

    async def wait(self) -> bool:
        self.waiting.set()
        return await super().wait()


class FakeMetaModule(Module):
    def __init__(self, name: str) -> None:
        self.name = name
        self.version = "1"
        self.calls: list[list[int]] = []
        # Set when a pack starts, and the pack waits for gate, which a test may never set
        self.started = asyncio.Event()
        self.gate = asyncio.Event()

    async def process_songs(self, song_ids: list[int], call: ModuleContext) -> ProcessedSongs:
        self.calls.append(list(song_ids))
        self.started.set()
        await asyncio.wait_for(self.gate.wait(), TIMEOUT_SECONDS)
        return ProcessedSongs(failed={}, merged={})


class TestWorkerPause(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeMetaModule(FAKE_NAME)
        loaded = self.add_module(FAKE_NAME, self.module, FAKE_PRIORITY)
        await get_module_registry().start_module(loaded)
        async with session_factory() as session:
            setting_service = SettingService(session)
            await DownloadWorker().register_download_settings(setting_service)
            await MetaWorker().register_meta_settings(setting_service)
            await DiscoverWorker().register_discover_settings(setting_service)
            await SuggestWorker().register_suggest_settings(setting_service)
            await FindWorker().register_find_settings(setting_service)
        self.loop_task: asyncio.Task | None = None

    async def stop_loop(self) -> None:
        if self.loop_task is None:
            return
        self.loop_task.cancel()
        await asyncio.gather(self.loop_task, return_exceptions=True)

    async def start_loop(self, worker: MetaWorker) -> asyncio.Event:
        # Runs the real loop; the returned event is set each time the loop goes to sleep
        waiting = asyncio.Event()
        worker.event = SignalingEvent(waiting)
        self.loop_task = asyncio.create_task(worker.run_worker())
        self.addAsyncCleanup(self.stop_loop)
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)
        return waiting

    async def settle_after_wake(self, worker: MetaWorker, waiting: asyncio.Event) -> None:
        # Wakes the loop and returns once it has looked again and gone back to sleep
        waiting.clear()
        worker.wake_worker()
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)

    async def save_songs(self, count: int, file_status: int = FileStatus.PLACED) -> list[int]:
        items = []
        for number in range(count):
            item = {
                "title": f"Song {number}",
                "file_status": file_status,
                "info_status": InfoStatus.PENDING,
                "origin": SongOrigin.UPLOAD,
            }
            items.append(item)
        async with session_factory() as session:
            songs = await SongService(session).save(items)
        song_ids = []
        for song in songs:
            song_ids.append(song.id)
        return song_ids

    async def find_meta_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 100)

    async def find_setting(self, key: str) -> Any:
        async with session_factory() as session:
            return await SettingService(session).get_value(key)

    async def find_file_status(self, song_id: int) -> int:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return songs[0].file_status

    async def test_paused_worker_starts_nothing_until_resumed(self) -> None:
        worker = MetaWorker()
        waiting = await self.start_loop(worker)
        await worker.pause_worker()
        await self.settle_after_wake(worker, waiting)

        song_ids = await self.save_songs(1)
        waiting.clear()
        await worker.queue_songs(song_ids, [])
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)
        self.assertEqual(self.module.calls, [])
        self.assertEqual(worker.running_tasks, {})
        self.assertEqual(len(await self.find_meta_works()), 1)

        await worker.resume_worker()
        await asyncio.wait_for(self.module.started.wait(), TIMEOUT_SECONDS)
        self.assertEqual(self.module.calls, [song_ids])

    async def test_pause_cancels_the_running_work_and_keeps_its_row(self) -> None:
        worker = MetaWorker()
        await self.start_loop(worker)
        song_ids = await self.save_songs(1)
        await worker.queue_songs(song_ids, [])
        await asyncio.wait_for(self.module.started.wait(), TIMEOUT_SECONDS)
        work_before = (await self.find_meta_works())[0]

        await worker.pause_worker()

        self.assertEqual(worker.running_tasks, {})
        self.assertEqual(worker.running_started_at, {})
        works = await self.find_meta_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].id, work_before.id)
        self.assertEqual(works[0].attempts, work_before.attempts)
        self.assertEqual(works[0].run_at, work_before.run_at)
        self.assertIsNone(works[0].last_error)

        self.module.started.clear()
        await worker.resume_worker()
        await asyncio.wait_for(self.module.started.wait(), TIMEOUT_SECONDS)
        self.assertEqual(self.module.calls, [song_ids, song_ids])

    async def test_pause_arriving_during_the_database_read_starts_nothing(self) -> None:
        song_ids = await self.save_songs(1)
        worker = MetaWorker()
        await worker.queue_songs(song_ids, [])

        # The pause comes right after the read of the next work, before the loop checks the flag
        original_find = worker.find_next_due_work

        async def find_then_pause() -> Work | None:
            work = await original_find()
            await worker.pause_worker()
            return work

        worker.find_next_due_work = find_then_pause
        await worker.start_due_works()

        self.assertEqual(worker.running_tasks, {})
        self.assertEqual(self.module.calls, [])
        self.assertEqual(len(await self.find_meta_works()), 1)

    async def test_a_look_that_fails_does_not_end_the_loop(self) -> None:
        # The database fails the first look: the loop logs it and goes on, and the next wake-up starts the work
        worker = MetaWorker()
        failures = []
        original_start = worker.start_due_works

        async def fail_the_first_look() -> float | None:
            if not failures:
                failures.append(True)
                raise RuntimeError("The database is gone")
            return await original_start()

        worker.start_due_works = fail_the_first_look
        with self.assertLogs("ov_radio.workers.pipelines.basic_pipeline_worker", level="ERROR") as logs:
            await self.start_loop(worker)
        self.assertIn("could not start its works", logs.output[0])

        song_ids = await self.save_songs(1)
        await worker.queue_songs(song_ids, [])
        await asyncio.wait_for(self.module.started.wait(), TIMEOUT_SECONDS)
        self.assertEqual(self.module.calls, [song_ids])

    async def test_pause_survives_a_restart(self) -> None:
        await MetaWorker().pause_worker()

        worker = MetaWorker()
        waiting = await self.start_loop(worker)
        self.assertTrue(worker.is_paused)

        song_ids = await self.save_songs(1)
        await self.settle_after_wake(worker, waiting)
        waiting.clear()
        await worker.queue_songs(song_ids, [])
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)
        self.assertEqual(self.module.calls, [])
        self.assertEqual(len(await self.find_meta_works()), 1)

    async def test_pausing_one_worker_does_not_touch_the_other(self) -> None:
        await DownloadWorker().pause_worker()

        self.assertEqual(await self.find_setting(DownloadWorker.PAUSED_KEY), True)
        self.assertEqual(await self.find_setting(MetaWorker.PAUSED_KEY), False)
        worker = MetaWorker()
        await self.start_loop(worker)
        self.assertFalse(worker.is_paused)

    async def test_download_song_left_downloading_fails_on_pause(self) -> None:
        song_ids = await self.save_songs(1, FileStatus.DOWNLOADING)
        await DownloadWorker().pause_worker()
        self.assertEqual(await self.find_file_status(song_ids[0]), FileStatus.FAILED)

    async def test_route_refuses_an_unknown_worker(self) -> None:
        with self.assertRaises(LookupError):
            await WorkController().switch_pause(worker="unknown", is_paused=True)

    async def test_route_pauses_and_resumes_and_status_carries_it(self) -> None:
        controller = WorkController()
        answer = await controller.switch_pause(worker="meta", is_paused=True)
        self.assertEqual(answer, {"name": "meta", "is_paused": True})

        async with session_factory() as session:
            status = await WorkerStatusService(session).build_status(controller.list_workers())
        flags = {}
        for worker_status in status["workers"]:
            flags[worker_status["name"]] = worker_status["is_paused"]
        expected_flags = {
            "download": False,
            "meta": True,
            "discover": False,
            "suggest": False,
            "find": False,
        }
        self.assertEqual(flags, expected_flags)

        answer = await controller.switch_pause(worker="meta", is_paused=False)
        self.assertEqual(answer, {"name": "meta", "is_paused": False})
        self.assertFalse(await self.find_setting(MetaWorker.PAUSED_KEY))


if __name__ == "__main__":
    unittest.main()
