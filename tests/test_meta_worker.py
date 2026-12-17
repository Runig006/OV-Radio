import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

from sqlalchemy.ext.asyncio import AsyncSession

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.song_controller import SongController
from ov_radio.database import engine, session_factory
from ov_radio.models.base import Base, utc_now
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

FIRST_NAME = "fakefirst"
SECOND_NAME = "fakesecond"
FIRST_PRIORITY = 10
SECOND_PRIORITY = 20
# The retry delay of a first failure is 60 seconds
FIRST_FAILURE_SECONDS = 60
# The keys of a work of the status
ITEM_KEYS = {
    "id",
    "type",
    "modules",
    "song_count",
    "playlist_id",
    "playlist_name",
    "source",
    "attempts",
    "last_error",
    "run_at",
    "started_at",
}


class FakeMetaModule(Module):
    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.version = "1"
        self.events = events
        self.calls: list[list[int]] = []
        # The songs that fail in the answer, by id, with their error
        self.error_by_song_id: dict[int, str] = {}
        # An exception that fails the whole pack
        self.raise_error: Exception | None = None

    async def process_songs(self, song_ids: list[int], session: AsyncSession, settings: dict[str, Any]) -> dict[int, str]:
        self.events.append(self.name)
        self.calls.append(list(song_ids))
        if self.raise_error is not None:
            raise self.raise_error
        answer = {}
        for song_id in song_ids:
            if song_id in self.error_by_song_id:
                answer[song_id] = self.error_by_song_id[song_id]
        return answer


class TestMetaWorker(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await engine.dispose()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        self.events: list[str] = []
        self.first = FakeMetaModule(FIRST_NAME, self.events)
        self.second = FakeMetaModule(SECOND_NAME, self.events)
        registry = get_module_registry()
        registry.modules_by_name[FIRST_NAME] = LoadedModule(FIRST_NAME, "1", FIRST_PRIORITY, "loaded", None, self.first)
        registry.modules_by_name[SECOND_NAME] = LoadedModule(SECOND_NAME, "1", SECOND_PRIORITY, "loaded", None,
                                                             self.second)
        self.addCleanup(registry.modules_by_name.pop, FIRST_NAME)
        self.addCleanup(registry.modules_by_name.pop, SECOND_NAME)
        async with session_factory() as session:
            setting_service = SettingService(session)
            await get_download_worker().register_download_settings(setting_service)
            await get_meta_worker().register_meta_settings(setting_service)

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def save_songs(self, count: int) -> list[int]:
        items = []
        for number in range(count):
            item = {
                "title": f"Song {number}",
                "file_status": FileStatus.PLACED,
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

    async def set_info_status(self, song_id: int, info_status: int) -> None:
        item = {
            "id": song_id,
            "info_status": info_status,
        }
        async with session_factory() as session:
            await SongService(session).save([item])

    async def find_info_status(self, song_id: int) -> int:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return songs[0].info_status

    async def find_meta_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 100)

    async def run_due_works(self, now: Any = None) -> None:
        # Runs the due works one by one, the way the loop does; the retries it saves wait for their time
        if now is None:
            now = utc_now()
        while True:
            async with session_factory() as session:
                work = await WorkService(session).find_next_due_work([WorkType.META], now, [], [])
            if work is None:
                return
            await get_meta_worker().run_work(work.id)

    async def build_status(self) -> dict[str, Any]:
        async with session_factory() as session:
            return await WorkerStatusService(session).build_status([get_download_worker(), get_meta_worker()])

    async def test_empty_modules_run_every_module_in_order(self) -> None:
        song_ids = await self.save_songs(2)
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()
        self.assertEqual(self.events, [FIRST_NAME, SECOND_NAME])
        self.assertEqual(self.first.calls, [song_ids])
        self.assertEqual(self.second.calls, [song_ids])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_modules_run_only_the_ones_named(self) -> None:
        song_ids = await self.save_songs(1)
        await get_meta_worker().queue_songs(song_ids, [SECOND_NAME])
        await self.run_due_works()
        self.assertEqual(self.events, [SECOND_NAME])

    async def test_module_switched_off_is_skipped(self) -> None:
        song_ids = await self.save_songs(1)
        get_module_registry().modules_by_name[SECOND_NAME].is_enabled = False
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()
        self.assertEqual(self.events, [FIRST_NAME])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_same_songs_asked_twice_make_two_works(self) -> None:
        song_ids = await self.save_songs(1)
        await get_meta_worker().queue_songs(song_ids, [])
        await get_meta_worker().queue_songs(song_ids, [])
        self.assertEqual(len(await self.find_meta_works()), 2)
        await self.run_due_works()
        self.assertEqual(self.events, [FIRST_NAME, SECOND_NAME, FIRST_NAME, SECOND_NAME])
        self.assertEqual(self.first.calls, [song_ids, song_ids])

    async def test_tagged_songs_reach_every_module(self) -> None:
        song_ids = await self.save_songs(1)
        await self.set_info_status(song_ids[0], InfoStatus.TAGGED)
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()
        self.assertEqual(self.first.calls, [song_ids])
        self.assertEqual(self.second.calls, [song_ids])

    async def test_failure_of_the_first_retries_it_with_the_second(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.error_by_song_id[song_ids[0]] = "boom"
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()

        # The second still gets both songs; the retry has only the failed one, for the modules from the first on
        self.assertEqual(self.second.calls, [song_ids])
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0].payload, {"song_ids": [song_ids[0]], "modules": [FIRST_NAME, SECOND_NAME]})
        self.assertEqual(retries[0].attempts, 1)
        self.assertEqual(retries[0].last_error, "boom")
        self.assertLess(abs((retries[0].run_at - utc_now()).total_seconds() - FIRST_FAILURE_SECONDS), 10)

    async def test_failure_of_the_second_retries_it_alone(self) -> None:
        song_ids = await self.save_songs(2)
        self.second.error_by_song_id[song_ids[0]] = "late"
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()

        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0].payload, {"song_ids": [song_ids[0]], "modules": [SECOND_NAME]})
        self.assertEqual(retries[0].last_error, "late")

    async def test_song_failing_in_both_modules_gives_one_retry(self) -> None:
        song_ids = await self.save_songs(1)
        self.first.error_by_song_id[song_ids[0]] = "first error"
        self.second.error_by_song_id[song_ids[0]] = "second error"
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()

        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0].payload, {"song_ids": song_ids, "modules": [FIRST_NAME, SECOND_NAME]})
        self.assertEqual(retries[0].last_error, "first error")

    async def test_exception_fails_the_whole_pack(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.raise_error = RuntimeError("down")
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()

        self.assertEqual(self.first.calls, [song_ids])
        self.assertEqual(self.second.calls, [song_ids])
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0].payload, {"song_ids": song_ids, "modules": [FIRST_NAME, SECOND_NAME]})
        self.assertEqual(retries[0].last_error, "down")

    async def test_max_attempts_drops_the_retry_with_a_log(self) -> None:
        song_ids = await self.save_songs(1)
        await get_meta_worker().queue_songs(song_ids, [])
        work = (await self.find_meta_works())[0]
        item = {
            "id": work.id,
            "attempts": 4,
        }
        async with session_factory() as session:
            await WorkService(session).save([item])
        self.first.error_by_song_id[song_ids[0]] = "boom"

        with self.assertLogs("ov_radio.workers", level="ERROR") as logs:
            await get_meta_worker().run_work(work.id)

        self.assertEqual(await self.find_meta_works(), [])
        log_text = "\n".join(logs.output)
        self.assertIn(str(song_ids[0]), log_text)
        self.assertIn("dropped after 5 attempts", log_text)
        self.assertIn("boom", log_text)

    async def test_retry_that_succeeds_leaves_no_works(self) -> None:
        song_ids = await self.save_songs(1)
        self.first.error_by_song_id[song_ids[0]] = "boom"
        await get_meta_worker().queue_songs(song_ids, [])
        await self.run_due_works()
        retry = (await self.find_meta_works())[0]

        self.first.error_by_song_id.clear()
        await self.run_due_works(retry.run_at + timedelta(seconds=1))
        self.assertEqual(self.events, [FIRST_NAME, SECOND_NAME, FIRST_NAME, SECOND_NAME])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_queue_splits_the_songs_by_pack_size(self) -> None:
        # The pack size is 50 by default: 51 songs make two works
        await get_meta_worker().queue_songs(list(range(1, 52)), [])
        sizes = []
        for work in await self.find_meta_works():
            sizes.append(len(work.payload["song_ids"]))
        self.assertEqual(sorted(sizes), [1, 50])

    async def test_scrape_does_not_change_the_info_status(self) -> None:
        song_ids = await self.save_songs(2)
        await self.set_info_status(song_ids[0], InfoStatus.TAGGED)
        answer = await SongController().scrape_songs([song_ids[0]], [])

        self.assertEqual(answer, {"queued": 1})
        self.assertEqual(await self.find_info_status(song_ids[0]), InfoStatus.TAGGED)
        works = await self.find_meta_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {"song_ids": [song_ids[0]], "modules": []})

    async def test_scrape_refuses_an_unknown_module_and_one_that_is_off(self) -> None:
        song_ids = await self.save_songs(1)
        with self.assertRaises(ValueError):
            await SongController().scrape_songs(song_ids, ["unknownmodule"])

        get_module_registry().modules_by_name[SECOND_NAME].is_enabled = False
        with self.assertRaises(ValueError):
            await SongController().scrape_songs(song_ids, [SECOND_NAME])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_status_lists_the_meta_work_with_its_modules(self) -> None:
        song_ids = await self.save_songs(2)
        await get_meta_worker().queue_songs(song_ids, [FIRST_NAME])

        status = await self.build_status()
        self.assertEqual(status["workers"][0]["name"], "download")
        meta = status["workers"][1]
        self.assertEqual(meta["name"], "meta")
        self.assertEqual(meta["waiting_total"], 1)
        waiting = meta["waiting"][0]
        self.assertEqual(waiting["type"], "meta")
        self.assertEqual(waiting["modules"], [FIRST_NAME])
        self.assertEqual(waiting["song_count"], 2)
        self.assertEqual(set(waiting.keys()), ITEM_KEYS)


if __name__ == "__main__":
    unittest.main()
