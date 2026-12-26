import unittest
from datetime import timedelta
from typing import Any

from ov_radio.testing.database_test_case import DatabaseTestCase

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.library.song_controller import SongController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.models.user import User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.meta_result import MetaResult
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.testing.catalog_samples import make_external_id
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

FIRST_NAME = "fakefirst"
SECOND_NAME = "fakesecond"
REQUIRING_NAME = "fakerequiring"
LATE_NAME = "fakelate"
FIRST_PROVIDER = "fakefirst.test"
LATE_PROVIDER = "fakelate.test"
FIRST_PRIORITY = 10
SECOND_PRIORITY = 20
# Seconds a retry waits after the first failure
FIRST_FAILURE_SECONDS = 60
# The keys of a work of the status
ITEM_KEYS = {
    "id",
    "type",
    "parent_id",
    "modules",
    "song_count",
    "playlist_id",
    "playlist_name",
    "radio_id",
    "radio_name",
    "source",
    "attempts",
    "last_error",
    "run_at",
    "started_at",
    "last_line",
}


class FakeMetaModule(Module):
    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.version = "1"
        self.events = events
        self.calls: list[list[int]] = []
        # The songs that fail in the answer, by id, with their error, and the ones it says it merged, with the one that
        # stays
        self.error_by_song_id: dict[int, str] = {}
        self.merged: dict[int, int] = {}
        # An exception that fails the whole pack
        self.raise_error: Exception | None = None

    async def process_songs(self, song_ids: list[int], call: ModuleContext) -> ProcessedSongs:
        self.events.append(self.name)
        self.calls.append(list(song_ids))
        if self.raise_error is not None:
            raise self.raise_error
        failed = {}
        for song_id in song_ids:
            if song_id in self.error_by_song_id:
                failed[song_id] = self.error_by_song_id[song_id]
        return ProcessedSongs(failed=failed, merged=dict(self.merged))


class FakeOwnerModule(FakeMetaModule):
    # Declares the provider the requiring module reads
    EXTERNAL_KEYS = {
        FIRST_PROVIDER: {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                },
            },
        },
    }


class FakeRequiringModule(FakeMetaModule):
    REQUIRES = (FIRST_PROVIDER,)


class TestMetaWorker(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.events: list[str] = []
        self.first = FakeOwnerModule(FIRST_NAME, self.events)
        self.second = FakeMetaModule(SECOND_NAME, self.events)
        first = self.add_module(FIRST_NAME, self.first, FIRST_PRIORITY)
        second = self.add_module(SECOND_NAME, self.second, SECOND_PRIORITY)
        await get_module_registry().start_module(first)
        await get_module_registry().start_module(second)
        await self.register_settings()

    def build_caller(self) -> User:
        return User(id=1, name="caller", password="test", permissions=[])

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
        # The meta works that wait for their time
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 100)

    async def run_meta(self, song_ids: list[int], module_names: list[str]) -> MetaResult:
        # One meta asked for, run to its end, and what it gave back
        await get_meta_worker().queue_songs(song_ids, module_names)
        work_ids = await self.run_due_works()
        async with session_factory() as session:
            work = (await WorkService(session).find_by_ids([work_ids[-1]]))[0]
        self.assertIsNone(work.run_at)
        self.assertIsNone(work.last_error)
        return MetaResult.from_payload(work.result)

    async def build_status(self) -> dict[str, Any]:
        async with session_factory() as session:
            return await WorkerStatusService(session).build_status([get_download_worker(), get_meta_worker()])

    async def test_empty_modules_run_every_module_in_order(self) -> None:
        song_ids = await self.save_songs(2)
        result = await self.run_meta(song_ids, [])
        self.assertEqual(self.events, [FIRST_NAME, SECOND_NAME])
        self.assertEqual(self.first.calls, [song_ids])
        self.assertEqual(self.second.calls, [song_ids])
        self.assertEqual(result, MetaResult(failed={}))
        self.assertEqual(await self.find_meta_works(), [])

    async def test_modules_run_only_the_ones_named(self) -> None:
        song_ids = await self.save_songs(1)
        await self.run_meta(song_ids, [SECOND_NAME])
        self.assertEqual(self.events, [SECOND_NAME])

    async def test_module_switched_off_is_skipped(self) -> None:
        song_ids = await self.save_songs(1)
        await get_module_registry().stop_module(get_module_registry().modules_by_name[SECOND_NAME])
        await self.run_meta(song_ids, [])
        self.assertEqual(self.events, [FIRST_NAME])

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
        await self.run_meta(song_ids, [])
        self.assertEqual(self.first.calls, [song_ids])
        self.assertEqual(self.second.calls, [song_ids])

    async def test_a_song_that_fails_in_a_module_comes_back_for_it_alone_and_the_next_one_still_gets_it(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.error_by_song_id[song_ids[0]] = "boom"

        result = await self.run_meta(song_ids, [])

        self.assertEqual(self.second.calls, [song_ids])
        self.assertEqual(result.failed, {FIRST_NAME: {song_ids[0]: "boom"}})
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        expected_payload = {
            "song_ids": [song_ids[0]],
            "modules": [FIRST_NAME],
        }
        self.assertEqual(retries[0].payload, expected_payload)
        self.assertIsNone(retries[0].parent_id)
        self.assertEqual(retries[0].attempts, 1)
        self.assertEqual(retries[0].last_error, "boom")
        self.assertLess(abs((retries[0].run_at - utc_now()).total_seconds() - FIRST_FAILURE_SECONDS), 10)

    async def test_a_failure_comes_back_with_the_modules_that_require_the_ids_of_its_module(self) -> None:
        # The requiring module never got the song: the first one failed to bring the ids it reads
        requiring = FakeRequiringModule(REQUIRING_NAME, self.events)
        await get_module_registry().start_module(self.add_module(REQUIRING_NAME, requiring, FIRST_PRIORITY - 5))
        song_ids = await self.save_songs(1)
        self.first.error_by_song_id[song_ids[0]] = "boom"

        await self.run_meta(song_ids, [])

        self.assertEqual(requiring.calls, [])
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        expected_payload = {
            "song_ids": song_ids,
            "modules": [FIRST_NAME, REQUIRING_NAME],
        }
        self.assertEqual(retries[0].payload, expected_payload)

    async def test_a_song_that_fails_in_two_modules_comes_back_once_for_both(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.error_by_song_id[song_ids[0]] = "boom"
        self.second.error_by_song_id[song_ids[0]] = "late"

        result = await self.run_meta(song_ids, [])

        expected_failed = {
            FIRST_NAME: {song_ids[0]: "boom"},
            SECOND_NAME: {song_ids[0]: "late"},
        }
        self.assertEqual(result.failed, expected_failed)
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        expected_payload = {
            "song_ids": [song_ids[0]],
            "modules": [FIRST_NAME, SECOND_NAME],
        }
        self.assertEqual(retries[0].payload, expected_payload)
        self.assertEqual(retries[0].last_error, "boom")

    async def test_songs_that_fail_in_different_modules_come_back_apart(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.error_by_song_id[song_ids[0]] = "boom"
        self.second.error_by_song_id[song_ids[1]] = "late"

        await self.run_meta(song_ids, [])

        first_payload = {
            "song_ids": [song_ids[0]],
            "modules": [FIRST_NAME],
        }
        second_payload = {
            "song_ids": [song_ids[1]],
            "modules": [SECOND_NAME],
        }
        payloads = []
        for retry in await self.find_meta_works():
            payloads.append(retry.payload)
        self.assertEqual(payloads, [first_payload, second_payload])

    async def test_an_exception_fails_the_whole_pack_of_that_module(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.raise_error = RuntimeError("down")

        with self.assertLogs("ov_radio.modules.pipelines.meta_flow", level="ERROR"):
            result = await self.run_meta(song_ids, [])

        self.assertEqual(self.second.calls, [song_ids])
        self.assertEqual(result.failed, {FIRST_NAME: {song_ids[0]: "down", song_ids[1]: "down"}})
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        expected_payload = {
            "song_ids": song_ids,
            "modules": [FIRST_NAME],
        }
        self.assertEqual(retries[0].payload, expected_payload)
        self.assertEqual(retries[0].last_error, "down")

    async def test_out_of_attempts_the_songs_that_failed_are_dropped_with_an_error(self) -> None:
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

        with self.assertLogs("ov_radio.workers.pipelines.meta_worker", level="ERROR") as logs:
            await get_meta_worker().run_work(work.id)

        self.assertEqual(await self.find_meta_works(), [])
        log_text = "\n".join(logs.output)
        self.assertIn(str(song_ids[0]), log_text)
        self.assertIn("dropped after 5 attempts", log_text)
        self.assertIn("boom", log_text)

    async def test_a_retry_that_succeeds_runs_only_its_modules_and_leaves_no_works(self) -> None:
        song_ids = await self.save_songs(1)
        self.first.error_by_song_id[song_ids[0]] = "boom"
        await self.run_meta(song_ids, [])
        retry = (await self.find_meta_works())[0]
        self.first.error_by_song_id.clear()
        item = {
            "id": retry.id,
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

        await self.run_due_works()

        self.assertEqual(self.events, [FIRST_NAME, SECOND_NAME, FIRST_NAME])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_the_modules_after_a_merge_get_the_song_that_stays(self) -> None:
        song_ids = await self.save_songs(3)
        self.first.merged = {song_ids[1]: song_ids[0]}

        await self.run_meta(song_ids, [])

        self.assertEqual(self.second.calls, [[song_ids[0], song_ids[2]]])

    async def test_a_song_merged_after_it_failed_comes_back_as_the_song_that_stays(self) -> None:
        song_ids = await self.save_songs(2)
        self.first.error_by_song_id[song_ids[1]] = "boom"
        self.second.merged = {song_ids[1]: song_ids[0]}

        result = await self.run_meta(song_ids, [])

        self.assertEqual(result.failed, {FIRST_NAME: {song_ids[0]: "boom"}})
        retries = await self.find_meta_works()
        self.assertEqual(len(retries), 1)
        expected_payload = {
            "song_ids": [song_ids[0]],
            "modules": [FIRST_NAME],
        }
        self.assertEqual(retries[0].payload, expected_payload)

    async def test_a_module_that_requires_ids_runs_after_their_owner_with_only_the_songs_that_have_them(self) -> None:
        # Its priority would put it first; it requires the ids of the first module, so it goes after it
        requiring = FakeRequiringModule(REQUIRING_NAME, self.events)
        await get_module_registry().start_module(self.add_module(REQUIRING_NAME, requiring, FIRST_PRIORITY - 5))
        song_ids = await self.save_songs(2)
        item = {
            "id": song_ids[1],
            "external_ids": [make_external_id(FIRST_PROVIDER, "id", "x")],
        }
        async with session_factory() as session:
            await SongService(session).save([item])

        await self.run_meta(song_ids, [])

        self.assertEqual(self.events, [FIRST_NAME, REQUIRING_NAME, SECOND_NAME])
        self.assertEqual(requiring.calls, [[song_ids[1]]])

    async def test_a_module_that_requires_ids_nobody_declares_or_its_own_back_fails_to_load(self) -> None:
        registry = get_module_registry()
        orphan = FakeRequiringModule(REQUIRING_NAME, self.events)
        orphan.REQUIRES = ("nobody.test",)
        orphan_loaded = self.add_module(REQUIRING_NAME, orphan)
        self.first.REQUIRES = (FIRST_PROVIDER,)
        circular = FakeOwnerModule("fakecircular", self.events)
        circular.REQUIRES = (FIRST_PROVIDER,)
        self.first.EXTERNAL_KEYS = dict(FakeOwnerModule.EXTERNAL_KEYS)
        circular_loaded = self.add_module("fakecircular", circular)

        with self.assertLogs("ov_radio.modules.module_registry", level="ERROR"):
            registry.check_meta_requires()

        self.assertEqual(orphan_loaded.state, "error")
        self.assertIn("requires the ids of nobody.test, which no module declares", orphan_loaded.error)
        self.assertEqual(circular_loaded.state, "error")
        self.assertEqual(registry.modules_by_name[FIRST_NAME].state, "error")
        self.assertEqual(registry.modules_by_name[SECOND_NAME].state, "loaded")

    async def test_a_module_that_requires_the_ids_of_one_that_fails_later_in_the_list_fails_too(self) -> None:
        # The owner comes after the requiring module in the list and fails for its own REQUIRES, so a single pass
        # would still find an owner for the requiring one
        registry = get_module_registry()
        requiring = FakeRequiringModule(REQUIRING_NAME, self.events)
        requiring.REQUIRES = (LATE_PROVIDER,)
        requiring_loaded = self.add_module(REQUIRING_NAME, requiring, SECOND_PRIORITY + 10)
        late = FakeMetaModule(LATE_NAME, self.events)
        late.EXTERNAL_KEYS = {LATE_PROVIDER: FakeOwnerModule.EXTERNAL_KEYS[FIRST_PROVIDER]}
        late.REQUIRES = ("nobody.test",)
        late_loaded = self.add_module(LATE_NAME, late, SECOND_PRIORITY + 20)

        with self.assertLogs("ov_radio.modules.module_registry", level="ERROR"):
            registry.check_meta_requires()

        self.assertEqual(late_loaded.state, "error")
        self.assertEqual(requiring_loaded.state, "error")
        self.assertIn(f"requires the ids of {LATE_PROVIDER}, which no module declares", requiring_loaded.error)
        self.assertEqual(registry.modules_by_name[FIRST_NAME].state, "loaded")
        self.assertEqual(registry.modules_by_name[SECOND_NAME].state, "loaded")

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
        answer = await SongController().scrape_songs([song_ids[0]], [], self.build_caller())

        self.assertEqual(answer, {"queued": 1})
        self.assertEqual(await self.find_info_status(song_ids[0]), InfoStatus.TAGGED)
        works = await self.find_meta_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {"song_ids": [song_ids[0]], "modules": []})

    async def test_scrape_refuses_an_unknown_module_and_one_that_is_off(self) -> None:
        song_ids = await self.save_songs(1)
        with self.assertRaises(ValueError):
            await SongController().scrape_songs(song_ids, ["unknownmodule"], self.build_caller())

        await get_module_registry().stop_module(get_module_registry().modules_by_name[SECOND_NAME])
        with self.assertRaises(ValueError):
            await SongController().scrape_songs(song_ids, [SECOND_NAME], self.build_caller())
        self.assertEqual(await self.find_meta_works(), [])

    async def test_status_lists_the_meta_work_with_its_modules(self) -> None:
        song_ids = await self.save_songs(2)
        await get_meta_worker().queue_songs(song_ids, [FIRST_NAME])

        status = await self.build_status()
        self.assertEqual(status["workers"][0]["name"], "download")
        meta = status["workers"][1]
        self.assertEqual(meta["name"], "meta")
        self.assertEqual(meta["queued_total"], 1)
        self.assertEqual(meta["scheduled_total"], 0)
        queued = meta["queued"][0]
        self.assertEqual(queued["type"], "meta")
        self.assertEqual(queued["modules"], [FIRST_NAME])
        self.assertEqual(queued["song_count"], 2)
        self.assertIsNone(queued["last_line"])
        self.assertEqual(set(queued.keys()), ITEM_KEYS)

    async def test_status_lists_a_work_due_later_as_scheduled(self) -> None:
        song_ids = await self.save_songs(1)
        await get_meta_worker().queue_songs(song_ids, [FIRST_NAME])
        works = await self.find_meta_works()
        async with session_factory() as session:
            await WorkService(session).save([{"id": works[0].id, "run_at": utc_now() + timedelta(hours=1)}])

        meta = (await self.build_status())["workers"][1]
        self.assertEqual(meta["queued"], [])
        self.assertEqual(meta["queued_total"], 0)
        self.assertEqual(meta["scheduled_total"], 1)
        self.assertEqual(meta["scheduled"][0]["id"], works[0].id)


if __name__ == "__main__":
    unittest.main()
