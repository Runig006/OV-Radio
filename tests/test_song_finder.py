import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from ov_radio.database import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_finder import add_found_song, find_wanted_song, list_found_songs
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase

FIRST_NAME = "fakefirst"
SECOND_NAME = "fakesecond"
THIRD_NAME = "fakethird"
DOWNLOAD_NAME = "fakedownload"
FAKE_KEY = "fakefinder.test"
FAKE_ID = "abc"
USER_ID = 1


class FakeFinderModule(Module):
    # Finds songs: answers the song of the id it was given, or none, and remembers the songs it was asked for
    def __init__(self, answer_id: int | None) -> None:
        self.answer_id = answer_id
        self.asked: list[Song] = []
        self.added: list[Song] = []

    async def find_song(self, wanted: Song, expires_at: datetime | None, call: ModuleCall) -> Song | None:
        self.asked.append(wanted)
        if self.answer_id is None:
            return None
        songs = await SongService(call.session).find_by_ids([self.answer_id])
        return songs[0]

    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        self.asked.append(wanted)
        if self.answer_id is None:
            return []
        songs = await SongService(call.session).find_by_ids([self.answer_id])
        return songs

    async def add_found_song(self, found: Song, call: ModuleCall) -> Song:
        self.added.append(found)
        songs = await SongService(call.session).find_by_ids([self.answer_id])
        return songs[0]


class FailingFinderModule(FakeFinderModule):
    # A finder whose search by hand fails
    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        raise RuntimeError("The service is down")


class FakeDownloadModule(Module):
    # Downloads songs from their key
    EXTERNAL_KEYS = {
        FAKE_KEY: {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://fake.test/{id}",
                },
            },
        },
    }

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        values = {
            "id": external_id,
        }
        return values

    async def download_songs(self, song_ids: list[int], call: ModuleCall,
                             cache_dir: Path) -> bool | AsyncIterator[tuple[Song, bool]]:
        return False


class TestSongFinder(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {FAKE_KEY: ExternalKey(FAKE_KEY, FakeDownloadModule.EXTERNAL_KEYS[FAKE_KEY])}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        artist_id = await create_artist("Ada")
        self.placed_id = await create_song("Placed", artist_id)
        external_ids = [make_external_id(FAKE_KEY, "id", FAKE_ID)]
        self.requested_id = await create_song("Requested", artist_id, None, None, external_ids)
        values = {
            "file_status": FileStatus.REQUESTED,
        }
        await save_song_values(self.requested_id, values)
        self.wanted = Song(title="Wanted", external_ids=[])

    # region Helpers

    async def start_modules(self, finders: list[FakeFinderModule]) -> None:
        names = [FIRST_NAME, SECOND_NAME, THIRD_NAME]
        for index, finder in enumerate(finders):
            loaded = self.add_module(names[index], finder, priority=10 * (index + 1))
            await get_module_registry().start_module(loaded)
        download_loaded = self.add_module(DOWNLOAD_NAME, FakeDownloadModule(), priority=50)
        await get_module_registry().start_module(download_loaded)
        await self.register_settings()

    async def find(self) -> Song | None:
        async with session_factory() as session:
            return await find_wanted_song(session, self.wanted, None, USER_ID)

    async def list_found(self) -> list[dict[str, Any]]:
        async with session_factory() as session:
            return await list_found_songs(session, self.wanted, USER_ID)

    async def add_found(self, module_name: str, found: Song) -> Song:
        async with session_factory() as session:
            return await add_found_song(session, module_name, found, USER_ID)

    async def find_song_download_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.SONG_DOWNLOAD], [], 50)

    # endregion

    async def test_the_first_module_that_answers_ends_the_chain(self) -> None:
        first = FakeFinderModule(None)
        second = FakeFinderModule(self.placed_id)
        third = FakeFinderModule(self.requested_id)
        await self.start_modules([first, second, third])

        song = await self.find()

        self.assertEqual(song.id, self.placed_id)
        self.assertEqual(len(first.asked), 1)
        self.assertEqual(len(second.asked), 1)
        self.assertEqual(third.asked, [])
        self.assertEqual(second.asked[0].title, "Wanted")

    async def test_a_song_that_is_not_requested_queues_no_download(self) -> None:
        await self.start_modules([FakeFinderModule(self.placed_id)])

        await self.find()

        self.assertEqual(await self.find_song_download_works(), [])

    async def test_a_requested_song_queues_one_song_download_and_a_second_call_queues_no_other(self) -> None:
        await self.start_modules([FakeFinderModule(self.requested_id)])

        first_song = await self.find()
        second_song = await self.find()

        self.assertEqual(first_song.id, self.requested_id)
        self.assertEqual(second_song.id, self.requested_id)
        works = await self.find_song_download_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {
            "song_ids": [self.requested_id],
        })

    async def test_the_download_of_a_requested_song_is_of_the_user_the_search_is_for(self) -> None:
        item = {
            "name": "owner",
            "password": "test",
            "permissions": [],
        }
        async with session_factory() as session:
            users = await UserService(session).save([item])
        await self.start_modules([FakeFinderModule(self.requested_id)])

        async with session_factory() as session:
            await find_wanted_song(session, self.wanted, None, users[0].id)

        works = await self.find_song_download_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].user_id, users[0].id)

    async def test_the_download_of_a_requested_song_of_nobody_has_no_user(self) -> None:
        await self.start_modules([FakeFinderModule(self.requested_id)])

        async with session_factory() as session:
            await find_wanted_song(session, self.wanted, None, None)
            await find_wanted_song(session, self.wanted, None, USER_ID)

        works = await self.find_song_download_works()
        self.assertEqual(len(works), 1)
        self.assertIsNone(works[0].user_id)

    async def test_nobody_finding_the_song_answers_none(self) -> None:
        first = FakeFinderModule(None)
        second = FakeFinderModule(None)
        await self.start_modules([first, second])

        self.assertIsNone(await self.find())
        self.assertEqual(len(first.asked), 1)
        self.assertEqual(len(second.asked), 1)

    async def test_without_a_running_finder_the_call_fails(self) -> None:
        await self.start_modules([])

        with self.assertRaisesRegex(InvalidInputError, "No running module finds songs"):
            await self.find()

    async def test_a_requested_song_without_a_download_module_fails(self) -> None:
        finder = FakeFinderModule(self.requested_id)
        loaded = self.add_module(FIRST_NAME, finder)
        await get_module_registry().start_module(loaded)
        await self.register_settings()

        with self.assertRaisesRegex(LookupError, "No running module downloads song"):
            await self.find()
        self.assertEqual(await self.find_song_download_works(), [])

    async def test_the_list_asks_every_module_and_does_not_stop_at_the_first_answer(self) -> None:
        first = FakeFinderModule(self.placed_id)
        second = FakeFinderModule(None)
        third = FakeFinderModule(self.requested_id)
        await self.start_modules([first, second, third])

        answers = await self.list_found()

        self.assertEqual([answer["module"] for answer in answers], [FIRST_NAME, SECOND_NAME, THIRD_NAME])
        self.assertEqual(len(first.asked), 1)
        self.assertEqual(len(second.asked), 1)
        self.assertEqual(len(third.asked), 1)
        self.assertEqual(answers[0]["songs"][0].id, self.placed_id)
        self.assertEqual(answers[1]["songs"], [])
        self.assertEqual(answers[2]["songs"][0].id, self.requested_id)
        self.assertEqual(await self.find_song_download_works(), [])

    async def test_a_module_that_fails_in_the_list_answers_its_error_and_the_others_answer(self) -> None:
        failing = FailingFinderModule(None)
        working = FakeFinderModule(self.placed_id)
        await self.start_modules([failing, working])

        answers = await self.list_found()

        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], {
            "module": FIRST_NAME,
            "error": "The service is down",
        })
        self.assertEqual(answers[1]["module"], SECOND_NAME)
        self.assertEqual(answers[1]["songs"][0].id, self.placed_id)

    async def test_the_list_without_a_running_finder_fails(self) -> None:
        await self.start_modules([])

        with self.assertRaisesRegex(InvalidInputError, "No running module finds songs"):
            await self.list_found()

    async def test_adding_a_requested_song_queues_its_download(self) -> None:
        first = FakeFinderModule(self.placed_id)
        second = FakeFinderModule(self.requested_id)
        await self.start_modules([first, second])

        song = await self.add_found(SECOND_NAME, self.wanted)

        self.assertEqual(song.id, self.requested_id)
        self.assertEqual(first.added, [])
        self.assertEqual(len(second.added), 1)
        works = await self.find_song_download_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {
            "song_ids": [self.requested_id],
        })

    async def test_adding_a_song_that_is_not_requested_queues_no_download(self) -> None:
        await self.start_modules([FakeFinderModule(self.placed_id)])

        song = await self.add_found(FIRST_NAME, self.wanted)

        self.assertEqual(song.id, self.placed_id)
        self.assertEqual(await self.find_song_download_works(), [])

    async def test_adding_with_a_module_that_does_not_run_fails(self) -> None:
        await self.start_modules([FakeFinderModule(self.placed_id)])

        with self.assertRaisesRegex(InvalidInputError, "nobody is not a running module that finds songs"):
            await self.add_found("nobody", self.wanted)
