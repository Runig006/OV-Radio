import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any
from unittest import mock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSong, RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission, User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.find_flow import FindFlow
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from tests.test_suggest_flow import FINDER_NAME, FINDER_PROVIDER, TIMEOUT_SECONDS, FakeSuggestModule

FLOW_LOGGER = "ov_radio.modules.pipelines.find_flow"
SOURCE_NAME = "fakesourcer"
SOURCE_TYPE = "fakefind.test"
# How far from the expected time an expiry may be, since the test and the flow do not run at the same instant
TOLERANCE = timedelta(minutes=5)


def build_found_hint(hint: SongHint) -> SongHint:
    # What the finder believes the found song is: the wanted one, with the id of its service
    external_id = SongExternalId(provider=FINDER_PROVIDER, key_type="id", external_id=hint.title, source=FINDER_NAME)
    return SongHint(
        title=hint.title,
        artists=list(hint.artists),
        duration=hint.duration,
        external_ids=[external_id],
    )


class FindingModule(Module):
    # Finds a wanted song by its title, from a source of its title. It does not find the titles of missing, fails for the
    # ones of failing, and on_find runs before it looks
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.missing: set[str] = set()
        self.failing: set[str] = set()
        self.on_find: Callable[[SongHint], Awaitable[None]] | None = None

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        found_sources = []
        for hint in hints:
            self.asked.append(hint.title)
            if self.on_find is not None:
                await self.on_find(hint)
            if hint.title in self.failing:
                raise RuntimeError("The finder broke")
            if hint.title in self.missing:
                continue
            source = {
                "type": SOURCE_TYPE,
                "ref": {
                    "key": hint.title,
                },
            }
            found_sources.append(FoundSource(hint, build_found_hint(hint), source))
        return found_sources


class SourceModule(Module):
    # Downloads the source of one song: the song of its key, saved new and named by the hint when the library has none
    SOURCE_TYPES = (SOURCE_TYPE,)

    def __init__(self) -> None:
        self.hints: list[SongHint | None] = []

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        self.hints.append(hint)
        return self.iterate_song(source["ref"]["key"], origin, hint, context.session)

    async def iterate_song(self, key: str, origin: int, hint: SongHint | None,
                           session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(session)
        songs = await song_service.find_songs_by_external_ids(FINDER_PROVIDER, "id", [key])
        if songs:
            if songs[0].deleted_at is None:
                yield songs[0], False
            return
        item = {
            "title": hint.title,
            "origin": origin,
            "file_status": FileStatus.PLACED,
            "info_status": InfoStatus.PENDING,
            "duration": hint.duration,
            "info_hint": hint.to_info_hint(),
            "external_ids": [make_external_id(FINDER_PROVIDER, "id", key)],
        }
        saved = await song_service.save([item])
        yield saved[0], True


class TestFindFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.suggester = FakeSuggestModule()
        self.finder = FindingModule()
        self.sourcer = SourceModule()
        self.loaded_modules = [
            self.add_module("suggestone", self.suggester),
            self.add_module(FINDER_NAME, self.finder),
            self.add_module(SOURCE_NAME, self.sourcer),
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
        self.zed_id = await create_artist("Zed")

    # region Helpers

    def build_caller(self) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    def build_wanted(self, title: str) -> SongHint:
        return SongHint(
            title=title,
            artists=["Zed"],
            duration=200,
        )

    async def add_to_queue(self, title: str, origin: int = RadioSongOrigin.HAND) -> int:
        song_id = await create_song(title, self.artist_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], origin)
        return song_id

    async def create_found_song(self, title: str, key: str) -> int:
        # A song of the library that has the id of the finder for that key
        song_id = await create_song(title, None, None, None, [make_external_id(FINDER_PROVIDER, "id", key)])
        await save_song_values(song_id, {"file_status": FileStatus.PLACED})
        return song_id

    async def queue_find(self, title: str, target: int = 50, radio_id: int | None = None) -> int:
        # A find work as the suggest work queues it, for the user of the radio
        if radio_id is None:
            radio_id = self.radio_id
        payload = {
            "radio_id": radio_id,
            "target": target,
            "wanted": self.build_wanted(title).to_payload(),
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

    async def list_radio_works(self, work_type: int) -> list[Work]:
        async with session_factory() as session:
            works = await WorkService(session).find_works_by_radio_ids([self.radio_id])
        found = []
        for work in works:
            if work.type == work_type:
                found.append(work)
        return found

    async def list_find_works(self) -> list[Work]:
        return await self.list_radio_works(WorkType.FIND_SONG)

    async def list_download_works(self) -> list[Work]:
        return await self.list_radio_works(WorkType.DOWNLOAD)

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

    async def run_downloads(self) -> None:
        # The downloads the finds queued, one after another, as the download worker runs them
        for work in await self.list_download_works():
            await get_download_worker().run_work(work.id)

    async def hold_until_all_started(self, count: int) -> None:
        # Every find of the test reaches the finder before any of them goes on, so they queue at once
        started = asyncio.Event()
        asked = []

        async def wait_for_the_others(wanted: SongHint) -> None:
            asked.append(wanted.title)
            if len(asked) >= count:
                started.set()
            await asyncio.wait_for(started.wait(), TIMEOUT_SECONDS)

        self.finder.on_find = wait_for_the_others

    # endregion

    # region One find

    async def test_a_found_song_is_downloaded_for_the_radio_and_goes_to_the_end_of_the_queue_as_discovered(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        second_id = await self.queue_find("w2")

        await self.run_find_work(first_id)
        await self.run_find_work(second_id)
        self.assertEqual(len(await self.list_download_works()), 2)
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        await self.run_downloads()

        self.assertEqual(await self.list_queue(), ["Seed", "w1", "w2"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1", "w2"])
        self.assertEqual(await self.list_find_works(), [])
        self.assertEqual(await self.list_download_works(), [])

    async def test_the_download_has_the_source_the_target_and_the_hint_of_the_finder_for_the_user_of_the_work(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1", target=7)

        await self.run_find_work(work_id)

        works = await self.list_download_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {
            "type": SOURCE_TYPE,
            "ref": {
                "key": "w1",
            },
            "radio_id": self.radio_id,
            "target": 7,
            "hint": build_found_hint(self.build_wanted("w1")).to_payload(),
        })
        self.assertEqual(works[0].user_id, self.user_id)
        await self.run_downloads()
        self.assertEqual(len(self.sourcer.hints), 1)
        self.assertEqual(self.sourcer.hints[0].to_payload(), build_found_hint(self.build_wanted("w1")).to_payload())

    async def test_the_finders_get_the_wanted_song_and_the_user_of_the_work(self) -> None:
        await self.add_to_queue("Seed")
        work_id = await self.queue_find("w1")

        with mock.patch("ov_radio.modules.pipelines.find_flow.find_wanted_source", return_value=None) as finder:
            await self.run_find_work(work_id)

        self.assertEqual(finder.call_args.args[1], self.build_wanted("w1"))
        self.assertEqual(finder.call_args.args[2], self.user_id)

    async def test_a_find_ends_without_searching_when_the_radio_has_the_target(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Old 1", RadioSongOrigin.DISCOVERED)
        await self.add_to_queue("Old 2", RadioSongOrigin.DISCOVERED)
        work_id = await self.queue_find("w1", target=2)

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, [])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["Old 1", "Old 2"])
        self.assertEqual(await self.list_find_works(), [])

    async def test_the_downloads_on_their_way_count_against_the_target(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1", target=1)
        second_id = await self.queue_find("w2", target=1)

        await self.run_find_work(first_id)
        await self.run_find_work(second_id)

        self.assertEqual(self.finder.asked, ["w1"])
        self.assertEqual(len(await self.list_download_works()), 1)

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
        self.assertEqual(await self.list_download_works(), [])

    async def test_a_song_of_the_library_goes_to_the_queue_without_asking_the_finders(self) -> None:
        await self.add_to_queue("Seed")
        song_id = await create_song("w1", self.zed_id)
        await save_song_values(song_id, {"duration": 200})
        work_id = await self.queue_find("w1")

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, [])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])
        self.assertEqual(await self.list_download_works(), [])

    async def test_a_suggested_song_of_the_library_is_found_by_its_file_whatever_its_ids_and_artists(self) -> None:
        # A song of the library with no external id, artist nor duration: the suggestion of it only proves it by its file
        await self.add_to_queue("Seed")
        song_id = await create_song("Uploaded", None)
        await save_song_values(song_id, {"file_status": FileStatus.PLACED, "md5": "0123456789abcdef0123456789abcdef"})
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            wanted = SongHint.from_song(songs[0])
        payload = {
            "radio_id": self.radio_id,
            "target": 50,
            "wanted": wanted.to_payload(),
        }
        item = {
            "type": WorkType.FIND_SONG,
            "user_id": self.user_id,
            "radio_id": self.radio_id,
            "payload": payload,
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])

        await self.run_find_work(works[0].id)

        self.assertEqual(self.finder.asked, [])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["Uploaded"])
        self.assertEqual(await self.list_download_works(), [])

    async def test_a_found_song_the_library_has_goes_to_the_queue_without_a_download(self) -> None:
        await self.add_to_queue("Seed")
        await self.create_found_song("Known as other", "w1")
        work_id = await self.queue_find("w1")

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, ["w1"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["Known as other"])
        self.assertEqual(await self.list_download_works(), [])

    async def test_a_song_in_the_trash_is_not_brought_back(self) -> None:
        await self.add_to_queue("Seed")
        trashed_id = await self.create_found_song("w1", "w1")
        await save_song_values(trashed_id, {"deleted_at": utc_now()})
        work_id = await self.queue_find("w1")

        await self.run_find_work(work_id)

        self.assertEqual(self.finder.asked, ["w1"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        self.assertEqual(await self.list_find_works(), [])
        self.assertEqual(await self.list_download_works(), [])

    async def test_a_song_of_the_library_is_not_added_when_the_downloads_on_their_way_fill_the_target(self) -> None:
        # Another find of the radio queued its download while this one searched: the last room is that download's
        await self.add_to_queue("Seed")
        await self.run_find_work(await self.queue_find("w1", target=1))
        song_id = await create_song("Known", self.zed_id)
        async with session_factory() as session:
            song = (await SongService(session).find_by_ids([song_id]))[0]

        with self.assertLogs(FLOW_LOGGER, level="INFO") as logs:
            await FindFlow(session_factory, get_module_registry()).add_library_song(self.radio_id, 1, song)

        self.assertIn(f"Radio {self.radio_id} find: Known not added, the discover has its songs", logs.output[-1])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        await self.run_downloads()
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])

    async def test_a_found_song_whose_download_failed_is_downloaded_again_instead_of_queued(self) -> None:
        await self.add_to_queue("Seed")
        failed_id = await self.create_found_song("w1", "w1")
        await save_song_values(failed_id, {"file_status": FileStatus.FAILED})
        work_id = await self.queue_find("w1")

        await self.run_find_work(work_id)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        downloads = await self.list_download_works()
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0].payload["ref"], {"key": "w1"})

    async def test_a_found_song_whose_file_is_missing_is_left_out(self) -> None:
        await self.add_to_queue("Seed")
        missing_id = await self.create_found_song("w1", "w1")
        await save_song_values(missing_id, {"file_status": FileStatus.MISSING})
        work_id = await self.queue_find("w1")

        with self.assertLogs(FLOW_LOGGER, level="INFO") as logs:
            await self.run_find_work(work_id)

        self.assertIn(f"Radio {self.radio_id} find: w1 has no file", logs.output[-1])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        self.assertEqual(await self.list_find_works(), [])
        self.assertEqual(await self.list_download_works(), [])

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

        self.assertEqual(len(await self.list_download_works()), 1)

    async def test_a_new_song_is_temporary_a_temporary_one_is_extended_and_a_permanent_one_is_left_alone(self) -> None:
        await self.add_to_queue("Seed")
        temporary_id = await self.create_found_song("old temporary", "old temporary")
        permanent_id = await self.create_found_song("old permanent", "old permanent")
        await save_song_values(temporary_id, {"expires_at": utc_now() + timedelta(hours=1)})
        await self.save_setting("radios.song_hours", 3)
        for title in ("brand new", "old temporary", "old permanent"):
            await self.run_find_work(await self.queue_find(title))
        await self.run_downloads()

        self.assertEqual(sorted(await self.list_queue(RadioSongOrigin.DISCOVERED)),
                         ["brand new", "old permanent", "old temporary"])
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
        downloads = await self.list_download_works()
        await asyncio.gather(*[get_download_worker().run_work(work.id) for work in downloads])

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

        await asyncio.gather(self.run_find_work(first_id), self.run_find_work(second_id))
        await self.run_downloads()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["same"])
        self.assertEqual(await self.list_find_works(), [])

    async def test_finds_at_once_never_take_the_queue_over_the_target(self) -> None:
        await self.add_to_queue("Seed")
        work_ids = []
        for title in ("w1", "w2", "w3", "w4"):
            work_ids.append(await self.queue_find(title, target=2))
        await self.hold_until_all_started(4)

        await asyncio.gather(*[self.run_find_work(work_id) for work_id in work_ids])
        self.assertEqual(len(await self.list_download_works()), 2)
        await self.run_downloads()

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

        self.assertEqual(len(await self.list_download_works()), 3)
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

        async def delete_the_radio(wanted: SongHint) -> None:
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

    async def test_while_a_find_or_its_download_waits_another_discover_is_refused_and_after_the_last_one_it_is_queued(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        second_id = await self.queue_find("w2")

        async def queue_discover() -> dict[str, Any]:
            async with session_factory() as session:
                return await RadioController().queue_discover(
                    radio_id=self.radio_id,
                    count=5,
                    module_name="suggestone",
                    session=session,
                    user=self.build_caller(),
                )

        self.assertEqual(await queue_discover(), {"queued": False})
        await self.run_find_work(first_id)
        await self.run_find_work(second_id)
        self.assertEqual(await queue_discover(), {"queued": False})
        await self.run_downloads()
        self.assertEqual(await queue_discover(), {"queued": True})

    async def test_a_parked_download_of_a_discover_neither_counts_nor_keeps_the_radio_discovering(self) -> None:
        await self.add_to_queue("Seed")
        await self.run_find_work(await self.queue_find("w1", target=1))
        download = (await self.list_download_works())[0]
        async with session_factory() as session:
            await WorkService(session).save([{"id": download.id, "run_at": PARKED_RUN_AT}])

        async with session_factory() as session:
            self.assertEqual(await RadioService(session).count_discovered_songs(self.radio_id), 0)
            answer = await RadioController().queue_discover(
                radio_id=self.radio_id,
                count=5,
                module_name="suggestone",
                session=session,
                user=self.build_caller(),
            )
        self.assertEqual(answer, {"queued": True})

    async def test_the_front_hears_the_radio_changed_when_the_last_work_ends(self) -> None:
        await self.add_to_queue("Seed")
        first_id = await self.queue_find("w1")
        self.finder.missing = {"w1"}

        with mock.patch("ov_radio.services.crud.work_service.get_ws_hub") as hub:
            await self.run_find_work(first_id)

        changes = []
        for call in hub.return_value.publish_change.call_args_list:
            if call.args[0] == "radios":
                changes.append(call.args)
        self.assertEqual(changes[-1], ("radios", [self.radio_id], []))
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_works_by_radio_ids([self.radio_id]), [])

    # endregion
