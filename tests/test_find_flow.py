import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from datetime import timedelta
from typing import Any
from unittest import mock

from sqlalchemy import select

from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSong, RadioSongOrigin
from ov_radio.models.song import Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.find_worker import get_find_worker
from tests.test_suggest_flow import (FINDER_NAME, FINDER_PROVIDER, TIMEOUT_SECONDS, TOLERANCE, FakeFinderModule,
                                     FakeSuggestModule, build_wanted)

FLOW_LOGGER = "ov_radio.modules.pipelines.find_flow"


class TestFindFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.suggester = FakeSuggestModule()
        self.finder = FakeFinderModule()
        self.loaded_modules = [
            self.add_module("suggestone", self.suggester),
            self.add_module(FINDER_NAME, self.finder),
        ]
        for loaded in self.loaded_modules:
            await get_module_registry().start_module(loaded)
        await self.register_settings()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id
            editor = {
                "user_id": user.id,
                "can_edit": True,
            }
            radio = {
                "name": "Mix",
                "users": [editor],
            }
            radios = await RadioService(session).save([radio])
            self.radio_id = radios[0].id
        self.artist_id = await create_artist("Ada")

    # region Helpers

    def build_caller(self) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    async def add_to_queue(self, title: str, origin: int = RadioSongOrigin.HAND) -> int:
        song_id = await create_song(title, self.artist_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], origin)
        return song_id

    async def queue_find(self, title: str, target: int = 50, radio_id: int | None = None) -> int:
        # A find work as the suggest work queues it, for the user of the radio
        if radio_id is None:
            radio_id = self.radio_id
        wanted = {
            "title": title,
            "variant": None,
            "duration": 200,
            "info_hint": {
                "title": title,
                "artists": ["Zed"],
            },
            "external_ids": [],
        }
        payload = {
            "radio_id": radio_id,
            "target": target,
            "wanted": wanted,
        }
        item = {
            "type": WorkType.FIND_SONG,
            "user_id": self.user_id,
            "radio_id": radio_id,
            "payload": payload,
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def list_find_works(self) -> list[Work]:
        async with session_factory() as session:
            works = await WorkService(session).find_works_by_radio_ids([self.radio_id])
        found = []
        for work in works:
            if work.type == WorkType.FIND_SONG:
                found.append(work)
        return found

    async def list_queue(self, origin: int | None = None) -> list[str]:
        async with session_factory() as session:
            rows, next_cursor, total = await RadioService(session).list_songs(self.radio_id, None, 500)
        titles = []
        for song, entry_origin in rows:
            if origin is None or entry_origin == origin:
                titles.append(song.title)
        return titles

    async def list_entries(self) -> list[RadioSong]:
        async with session_factory() as session:
            result = await session.scalars(select(RadioSong).where(RadioSong.radio_id == self.radio_id))
            return list(result.all())

    async def run_find_work(self, work_id: int) -> None:
        await get_find_worker().run_work(work_id)

    async def hold_until_all_started(self, count: int) -> None:
        # Every find of the test reaches the finder before any of them goes on, so they add their songs at once
        started = asyncio.Event()
        asked = []

        async def wait_for_the_others(wanted: Song) -> None:
            asked.append(wanted.title)
            if len(asked) >= count:
                started.set()
            await asyncio.wait_for(started.wait(), TIMEOUT_SECONDS)

        self.finder.on_find = wait_for_the_others

    # endregion

    # region One find

    async def test_a_find_adds_its_song_to_the_end_of_the_queue_as_discovered_and_ends(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        second_id = await self.queue_find("w2")

        await self.run_find_work(first_id)
        await self.run_find_work(second_id)

        self.assertEqual(await self.list_queue(), ["Seed", "w1", "w2"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1", "w2"])
        self.assertEqual(await self.list_find_works(), [])

    async def test_the_find_asks_the_chain_for_the_song_it_was_given_with_the_user_of_the_work(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")

        with mock.patch("ov_radio.modules.pipelines.find_flow.find_wanted_song", return_value=None) as finder:
            await self.run_find_work(work_id)

        wanted = finder.call_args.args[1]
        self.assertEqual(wanted.title, "w1")
        self.assertEqual(wanted.duration, 200)
        expected_hint = {
            "title": "w1",
            "artists": ["Zed"],
        }
        self.assertEqual(wanted.info_hint, expected_hint)
        self.assertEqual(finder.call_args.args[3], self.user_id)

    async def test_the_external_ids_of_the_wanted_song_go_to_the_chain(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")
        external_id = {
            "provider": "youtube.com",
            "key_type": "id",
            "external_id": "abc",
            "source": "youtube",
        }
        async with session_factory() as session:
            work = (await WorkService(session).find_by_ids([work_id]))[0]
            payload = dict(work.payload)
            payload["wanted"] = dict(payload["wanted"])
            payload["wanted"]["external_ids"] = [external_id]
            item = {
                "id": work_id,
                "payload": payload,
            }
            await WorkService(session).save([item])

        with mock.patch("ov_radio.modules.pipelines.find_flow.find_wanted_song", return_value=None) as finder:
            await self.run_find_work(work_id)

        wanted = finder.call_args.args[1]
        self.assertEqual([(item.provider, item.key_type, item.external_id, item.source) for item in wanted.external_ids],
                         [("youtube.com", "id", "abc", "youtube")])

    async def test_a_find_ends_without_searching_when_the_radio_has_the_target(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Old 1", RadioSongOrigin.DISCOVERED)
        await self.add_to_queue("Old 2", RadioSongOrigin.DISCOVERED)
        work_id = await self.queue_find("w1", target=2)

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, [])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["Old 1", "Old 2"])
        self.assertEqual(await self.list_find_works(), [])

    async def test_a_song_not_found_ends_the_work_without_an_error(self) -> None:
        await self.add_to_queue("Seed")
        self.finder.missing = {"w1"}
        work_id = await self.queue_find("w1")

        with self.assertLogs(FLOW_LOGGER, level="INFO") as logs:
            with self.assertNoLogs("ov_radio.workers", level="WARNING"):
                await self.run_find_work(work_id)

        self.assertIn(f"Radio {self.radio_id} find: w1 not found", logs.output[0])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        self.assertEqual(await self.list_find_works(), [])

    async def test_a_song_in_the_trash_is_not_added(self) -> None:
        await self.add_to_queue("Seed")
        trashed_id = await create_song("w1", external_ids=[make_external_id(FINDER_PROVIDER, "id", "w1")])
        await save_song_values(trashed_id, {"deleted_at": utc_now()})
        work_id = await self.queue_find("w1")

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, ["w1"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        self.assertEqual(await self.list_find_works(), [])

    async def test_a_real_failure_goes_through_the_retry_and_backoff_of_the_worker(self) -> None:
        await self.add_to_queue("Seed")
        self.finder.failing = {"w1"}
        work_id = await self.queue_find("w1")

        with self.assertLogs("ov_radio", level="ERROR"):
            await self.run_find_work(work_id)

        async with session_factory() as session:
            work = (await WorkService(session).find_by_ids([work_id]))[0]
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "The finder broke")
        self.assertGreater(work.run_at, utc_now())
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])

    async def test_a_work_that_fails_every_attempt_is_dropped(self) -> None:
        await self.add_to_queue("Seed")
        self.finder.failing = {"w1"}
        work_id = await self.queue_find("w1")
        async with session_factory() as session:
            item = {
                "id": work_id,
                "attempts": 4,
            }
            await WorkService(session).save([item])

        with self.assertLogs("ov_radio", level="ERROR"):
            await self.run_find_work(work_id)

        self.assertEqual(await self.list_find_works(), [])

    async def test_without_a_finder_module_at_the_run_the_work_waits_for_it(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")
        await get_module_registry().stop_module(self.loaded_modules[1])

        await self.run_find_work(work_id)

        parked = (await self.list_find_works())[0]
        self.assertEqual(parked.run_at, PARKED_RUN_AT)
        self.assertEqual(parked.attempts, 0)
        self.assertEqual(parked.last_error, "No running module finds songs")

        await get_module_registry().start_module(self.loaded_modules[1])
        await get_find_worker().unpark_works()
        self.assertLessEqual((await self.list_find_works())[0].run_at, utc_now())
        await self.run_find_work(work_id)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])

    async def test_a_new_song_is_temporary_a_temporary_one_is_extended_and_a_permanent_one_is_left_alone(self) -> None:
        await self.add_to_queue("Seed")
        temporary_id = await create_song("old temporary", external_ids=[make_external_id(FINDER_PROVIDER, "id", "old temporary")])
        permanent_id = await create_song("old permanent", external_ids=[make_external_id(FINDER_PROVIDER, "id", "old permanent")])
        await save_song_values(temporary_id, {"expires_at": utc_now() + timedelta(hours=1)})
        await self.save_setting("radios.song_hours", 3)
        for title in ("brand new", "old temporary", "old permanent"):
            await self.run_find_work(await self.queue_find(title))

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["brand new", "old temporary", "old permanent"])
        async with session_factory() as session:
            new_song = (await SongService(session).find_songs_by_external_ids(FINDER_PROVIDER, "id", ["brand new"]))[0]
        expected = utc_now() + timedelta(hours=3)
        self.assertLess(abs(new_song.expires_at - expected), TOLERANCE)
        self.assertLess(abs((await find_song(temporary_id)).expires_at - expected), TOLERANCE)
        self.assertIsNone((await find_song(permanent_id)).expires_at)

    # endregion

    # region Finds at once

    async def test_finds_of_the_same_radio_at_once_give_distinct_sorts_and_no_duplicates(self) -> None:
        await self.add_to_queue("Seed")
        titles = ["w1", "w2", "w3", "w4", "w5"]
        work_ids = []
        for title in titles:
            work_ids.append(await self.queue_find(title))
        await self.hold_until_all_started(len(titles))

        await asyncio.gather(*[self.run_find_work(work_id) for work_id in work_ids])

        entries = await self.list_entries()
        sorts = [entry.sort for entry in entries]
        self.assertEqual(len(entries), 6)
        self.assertEqual(len(set(sorts)), 6)
        self.assertEqual(sorted(sorts), list(range(6)))
        self.assertEqual(sorted(await self.list_queue(RadioSongOrigin.DISCOVERED)), titles)
        self.assertEqual(await self.list_find_works(), [])

    async def test_two_finds_of_the_same_song_at_once_leave_one_copy_in_the_queue(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("same")
        second_id = await self.queue_find("same")
        await self.hold_until_all_started(2)

        # The finder of the test saves the same new song twice at once, so one of the works may fail on the external id of the
        # song and come back as a retry; it finds the song the other one saved
        await asyncio.gather(self.run_find_work(first_id), self.run_find_work(second_id))
        self.finder.on_find = None
        for work in await self.list_find_works():
            await self.run_find_work(work.id)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["same"])
        self.assertEqual(await self.list_find_works(), [])

    async def test_finds_at_once_never_take_the_queue_over_the_target(self) -> None:
        await self.add_to_queue("Seed")
        work_ids = []
        for title in ("w1", "w2", "w3", "w4"):
            work_ids.append(await self.queue_find(title, target=2))
        await self.hold_until_all_started(4)

        await asyncio.gather(*[self.run_find_work(work_id) for work_id in work_ids])

        self.assertEqual(len(await self.list_queue(RadioSongOrigin.DISCOVERED)), 2)
        self.assertEqual(await self.list_find_works(), [])

    async def test_the_worker_runs_the_finds_of_one_radio_side_by_side(self) -> None:
        await self.add_to_queue("Seed")
        await self.save_setting("find.parallel_works", 3)
        for title in ("w1", "w2", "w3"):
            await self.queue_find(title)
        await self.hold_until_all_started(3)
        worker = type(get_find_worker())()

        await worker.start_due_works()
        self.assertEqual(len(worker.running_tasks), 3)
        await asyncio.wait_for(asyncio.gather(*list(worker.running_tasks.values())), TIMEOUT_SECONDS)

        self.assertEqual(len(await self.list_queue(RadioSongOrigin.DISCOVERED)), 3)
        self.assertEqual(await self.list_find_works(), [])

    # endregion

    # region Radio gone

    async def test_a_radio_deleted_before_the_run_ends_the_find_quietly(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")
        async with session_factory() as session:
            await RadioService(session).delete([self.radio_id])

        with self.assertNoLogs("ov_radio", level="WARNING"):
            await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, [])

    async def test_a_radio_deleted_while_the_song_is_searched_ends_the_find_quietly(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")

        async def delete_the_radio(wanted: Song) -> None:
            async with session_factory() as session:
                await RadioService(session).delete([self.radio_id])

        self.finder.on_find = delete_the_radio

        with self.assertNoLogs("ov_radio", level="WARNING"):
            await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, ["w1"])
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_by_ids([work_id]), [])
            self.assertEqual(await RadioService(session).find_plain_by_ids([self.radio_id]), [])

    # endregion

    # region Discovering

    async def test_while_a_find_waits_or_runs_another_discover_is_refused_and_after_the_last_one_it_is_queued(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        second_id = await self.queue_find("w2")

        async def queue_discover() -> dict[str, Any]:
            async with session_factory() as session:
                return await RadioController().queue_discover(
                    radio_id=self.radio_id,
                    count=5,
                    session=session,
                    user=self.build_caller(),
                )

        self.assertEqual(await queue_discover(), {"queued": False})
        await self.run_find_work(first_id)
        self.assertEqual(await queue_discover(), {"queued": False})
        await self.run_find_work(second_id)
        self.assertEqual(await queue_discover(), {"queued": True})

    async def test_the_front_hears_the_radio_changed_when_the_last_find_ends(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        second_id = await self.queue_find("w2")

        with mock.patch("ov_radio.services.crud.work_service.get_ws_hub") as hub:
            await self.run_find_work(first_id)
            await self.run_find_work(second_id)

        changes = []
        for call in hub.return_value.publish_change.call_args_list:
            if call.args[0] == "radios":
                changes.append(call.args)
        self.assertEqual(changes[-1], ("radios", [self.radio_id], []))
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_works_by_radio_ids([self.radio_id]), [])

    # endregion
