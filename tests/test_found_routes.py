import ov_radio.testing.test_environment  # noqa: F401

from datetime import datetime
from typing import Any
from unittest.mock import patch

from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, make_external_id
from ov_radio.testing.http_test_case import HttpTestCase
from tests.test_song_trash import DOWNLOAD_NAME, FAKE_KEY, FakeDownloadModule

FINDER_NAME = "fakefoundfinder"
FAILING_NAME = "fakefoundfailing"
SEARCH = {
    "title": "Wanted",
    "artists": ["Ada"],
    "duration": 200,
}


class FakeFinderModule(Module):
    # Finds songs: lists the songs of the library it was given and the ones that are not saved; adds like a module that
    # downloads, saving the new song REQUESTED
    def __init__(self, library_ids: list[int], unsaved: list[Song]) -> None:
        self.library_ids = library_ids
        self.unsaved = unsaved

    async def find_song(self, wanted: Song, expires_at: datetime | None, call: ModuleCall) -> Song | None:
        return None

    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        songs = list(await SongService(call.session).find_by_ids(self.library_ids))
        songs.extend(self.unsaved)
        return songs

    async def add_found_song(self, found: Song, call: ModuleCall) -> Song:
        if found.id is not None:
            songs = await SongService(call.session).find_by_ids([found.id])
            return songs[0]
        external_ids = []
        for external_id in found.external_ids:
            item = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
            }
            external_ids.append(item)
        item = {
            "title": found.title,
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "file_status": FileStatus.REQUESTED,
            "info_status": InfoStatus.PENDING,
            "external_ids": external_ids,
        }
        songs = await SongService(call.session).save([item])
        return songs[0]


class FailingFinderModule(FakeFinderModule):
    # A finder whose search by hand fails
    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        raise RuntimeError("The service is down")


def build_unsaved_song(title: str, video_id: str) -> Song:
    hint = SongHint(
        title=title,
        artists=["Ada"],
        album="Album",
    )
    external_id = SongExternalId(provider=FAKE_KEY, key_type="id", external_id=video_id)
    return Song(
        title=title,
        duration=100,
        info_hint=hint.to_info_hint(),
        external_ids=[external_id],
    )


class TestFoundRoutes(HttpTestCase):
    # /songs/found lists what the modules that find songs have, /songs/found/add adds the one the user chose

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {FAKE_KEY: ExternalKey(FAKE_KEY, FakeDownloadModule.EXTERNAL_KEYS[FAKE_KEY])}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        artist_id = await create_artist("Ada")
        self.library_id = await create_song("Library", artist_id, None, None, [make_external_id(FAKE_KEY, "id", "lib")])
        self.trashed_id = await create_song("Trashed", artist_id, None, None, [make_external_id(FAKE_KEY, "id", "bin")])
        async with session_factory() as session:
            await SongService(session).delete([self.trashed_id], trash=True)
        await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])

    # region Helpers

    async def start_modules(self, finders: dict[str, FakeFinderModule]) -> None:
        priority = 10
        for name, finder in finders.items():
            loaded = self.add_module(name, finder, priority=priority)
            await get_module_registry().start_module(loaded)
            priority = priority + 10
        download_loaded = self.add_module(DOWNLOAD_NAME, FakeDownloadModule(), priority=50)
        await get_module_registry().start_module(download_loaded)
        await self.register_settings()

    async def find_found(self) -> Any:
        return await self.client.request("QUERY", "/songs/found", json=SEARCH)

    async def add_found(self, module: str, song: dict[str, Any]) -> Any:
        return await self.client.post("/songs/found/add", json={"module": module, "song": song})

    # endregion

    async def test_the_found_songs_say_which_are_in_the_library_which_are_not_saved_and_which_are_in_the_trash(self) -> None:
        unsaved = build_unsaved_song("Unsaved", "new")
        await self.start_modules({FINDER_NAME: FakeFinderModule([self.library_id, self.trashed_id], [unsaved])})

        response = await self.find_found()

        self.assertEqual(response.status_code, 200, msg=response.text)
        results = response.json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["module"], FINDER_NAME)
        songs = results[0]["songs"]
        self.assertEqual(len(songs), 3)
        self.assertEqual(songs[0]["id"], self.library_id)
        self.assertEqual(songs[0]["artists"], ["Ada"])
        self.assertFalse(songs[0]["deleted"])
        self.assertEqual(songs[0]["file_status"], FileStatus.PLACED)
        self.assertEqual(songs[1]["id"], self.trashed_id)
        self.assertTrue(songs[1]["deleted"])
        self.assertIsNone(songs[2]["id"])
        self.assertFalse(songs[2]["deleted"])
        self.assertIsNone(songs[2]["file_status"])
        self.assertEqual(songs[2]["artists"], ["Ada"])
        self.assertEqual(songs[2]["album"], "Album")
        self.assertEqual(songs[2]["external_ids"], [{"provider": FAKE_KEY, "key_type": "id", "external_id": "new"}])

    async def test_a_module_that_fails_answers_its_error_and_the_others_still_answer(self) -> None:
        await self.start_modules({
            FAILING_NAME: FailingFinderModule([], []),
            FINDER_NAME: FakeFinderModule([self.library_id], []),
        })

        response = await self.find_found()

        self.assertEqual(response.status_code, 200, msg=response.text)
        results = response.json()["results"]
        self.assertEqual(results[0], {"module": FAILING_NAME, "error": "The service is down"})
        self.assertEqual(results[1]["module"], FINDER_NAME)
        self.assertEqual(results[1]["songs"][0]["id"], self.library_id)

    async def test_without_a_running_finder_the_search_is_refused(self) -> None:
        response = await self.find_found()

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "No running module finds songs"})

    async def test_adding_a_song_that_is_not_saved_saves_it_and_queues_its_download(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([], [])})
        body = {
            "title": "Unsaved",
            "artists": ["Ada"],
            "album": "Album",
            "duration": 100,
            "external_ids": [{"provider": FAKE_KEY, "key_type": "id", "external_id": "new"}],
        }

        response = await self.add_found(FINDER_NAME, body)

        self.assertEqual(response.status_code, 200, msg=response.text)
        added = response.json()
        self.assertEqual(added["title"], "Unsaved")
        self.assertEqual(added["file_status"], FileStatus.REQUESTED)
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.SONG_DOWNLOAD], [], 50)
        self.assertEqual([work.payload for work in works], [{"song_ids": [added["id"]]}])

    async def test_adding_a_song_of_the_library_returns_it_without_queueing_anything(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([self.library_id], [])})
        body = {
            "id": self.library_id,
            "title": "Library",
            "artists": ["Ada"],
            "duration": 200,
            "external_ids": [{"provider": FAKE_KEY, "key_type": "id", "external_id": "lib"}],
        }

        response = await self.add_found(FINDER_NAME, body)

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), {"id": self.library_id, "title": "Library", "file_status": FileStatus.PLACED})
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_waiting_works([WorkType.SONG_DOWNLOAD], [], 50), [])

    async def test_adding_to_a_module_that_is_not_running_is_refused(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([], [])})
        body = {
            "title": "Unsaved",
            "artists": ["Ada"],
            "duration": 100,
            "external_ids": [],
        }

        response = await self.add_found("nomodule", body)

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "nomodule is not a running module that finds songs"})

    async def test_the_found_routes_need_the_edit_permission(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([self.library_id], [])})
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])
        body = {
            "title": "Unsaved",
            "artists": ["Ada"],
            "duration": 100,
            "external_ids": [],
        }

        found = await self.find_found()
        added = await self.add_found(FINDER_NAME, body)

        self.assertEqual(found.status_code, 403, msg=found.text)
        self.assertEqual(added.status_code, 403, msg=added.text)
