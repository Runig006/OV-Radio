import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.hint_reader import read_song_hint
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, make_external_id, make_source_form
from ov_radio.testing.http_test_case import HttpTestCase
from tests.test_song_trash import FAKE_KEY, FakeDownloadModule

FINDER_NAME = "fakefoundfinder"
FAILING_NAME = "fakefoundfailing"
SOURCE_NAME = "fakefoundsource"
SOURCE_TYPE = "fakefound.test"
SEARCH = {
    "title": "Wanted",
    "artists": ["Ada"],
    "duration": 200,
}


def build_found_hint(title: str, video_id: str) -> SongHint:
    external_id = SongExternalId(provider=FAKE_KEY, key_type="id", external_id=video_id, source=FINDER_NAME)
    return SongHint(
        title=title,
        artists=["Ada"],
        album="Album",
        duration=100,
        external_ids=[external_id],
    )


def build_source(video_id: str) -> dict[str, Any]:
    return {
        "type": SOURCE_TYPE,
        "ref": {
            "video_id": video_id,
        },
    }


class FakeFinderModule(Module):
    # Finds the songs it was given, each from the source of its id
    def __init__(self, found: list[SongHint]) -> None:
        self.found = found

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        found_sources = []
        for hint in hints:
            for found_hint in self.found:
                found_sources.append(FoundSource(hint, found_hint, build_source(found_hint.external_ids[0].external_id)))
        return found_sources


class FailingFinderModule(Module):
    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        raise RuntimeError("The service is down")


class FakeSourceModule(Module):
    # Takes the sources of its type; its downloads never run in these tests
    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(SOURCE_TYPE)]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        pass

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> bool | AsyncIterator[tuple[Song, bool]]:
        return False


class TestFoundRoutes(HttpTestCase):
    # /songs/found lists the library and what the modules that find songs found; a found song is added as a download

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {FAKE_KEY: ExternalKey(FAKE_KEY, FakeDownloadModule.EXTERNAL_KEYS[FAKE_KEY])}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        artist_id = await create_artist("Ada")
        self.library_id = await create_song("Wanted", artist_id, None, None, [make_external_id(FAKE_KEY, "id", "lib")])
        self.trashed_id = await create_song("Trashed", artist_id, None, None, [make_external_id(FAKE_KEY, "id", "bin")])
        async with session_factory() as session:
            await SongService(session).delete([self.trashed_id], trash=True)
        await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT, Permission.LIBRARY_ADD])

    # region Helpers

    async def start_modules(self, finders: dict[str, Module]) -> None:
        priority = 10
        for name, finder in finders.items():
            loaded = self.add_module(name, finder, priority=priority)
            await get_module_registry().start_module(loaded)
            priority = priority + 10
        source_loaded = self.add_module(SOURCE_NAME, FakeSourceModule(), priority=50)
        await get_module_registry().start_module(source_loaded)
        await self.register_settings()

    async def find_found(self) -> Any:
        return await self.client.request("QUERY", "/songs/found", json=SEARCH)

    # endregion

    async def test_the_found_songs_come_with_their_source_and_hint_and_the_song_of_the_library_that_has_them(self) -> None:
        found = [
            build_found_hint("Wanted", "lib"),
            build_found_hint("Trashed", "bin"),
            build_found_hint("New", "new"),
        ]
        await self.start_modules({FINDER_NAME: FakeFinderModule(found)})

        response = await self.find_found()

        self.assertEqual(response.status_code, 200, msg=response.text)
        library = response.json()["library"]
        self.assertEqual(len(library), 1)
        self.assertEqual(library[0]["id"], self.library_id)
        self.assertEqual(library[0]["artists"], ["Ada"])
        results = response.json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["module"], FINDER_NAME)
        songs = results[0]["songs"]
        self.assertEqual(len(songs), 3)
        self.assertEqual(songs[0]["song_id"], self.library_id)
        self.assertFalse(songs[0]["deleted"])
        self.assertEqual(songs[1]["song_id"], self.trashed_id)
        self.assertTrue(songs[1]["deleted"])
        self.assertIsNone(songs[2]["song_id"])
        self.assertFalse(songs[2]["deleted"])
        self.assertEqual(songs[2]["artists"], ["Ada"])
        self.assertEqual(songs[2]["album"], "Album")
        self.assertEqual(songs[2]["source"], build_source("new"))
        self.assertEqual(songs[2]["hint"], build_found_hint("New", "new").to_payload())

    async def test_a_module_that_fails_answers_its_error_and_the_others_still_answer(self) -> None:
        await self.start_modules({
            FAILING_NAME: FailingFinderModule(),
            FINDER_NAME: FakeFinderModule([build_found_hint("New", "new")]),
        })

        response = await self.find_found()

        self.assertEqual(response.status_code, 200, msg=response.text)
        results = response.json()["results"]
        self.assertEqual(results[0], {"module": FAILING_NAME, "error": "The service is down"})
        self.assertEqual(results[1]["module"], FINDER_NAME)
        self.assertEqual(results[1]["songs"][0]["source"], build_source("new"))

    async def test_without_a_running_finder_the_search_is_refused(self) -> None:
        response = await self.find_found()

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "No running module finds songs"})

    async def test_a_found_song_is_added_as_a_download_with_its_hint(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([build_found_hint("New", "new")])})
        song = (await self.find_found()).json()["results"][0]["songs"][0]
        body = {
            "type": song["source"]["type"],
            "ref": song["source"]["ref"],
            "hint": song["hint"],
        }

        response = await self.client.post("/downloads/add", json=body)

        self.assertEqual(response.status_code, 202, msg=response.text)
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.IMPORT], [], 50)
        self.assertEqual(len(works), 1)
        payload = {
            "source": {
                "type": SOURCE_TYPE,
                "ref": {
                    "video_id": "new",
                },
                "options": {},
            },
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "hint": build_found_hint("New", "new").to_payload(),
            "account_user_id": works[0].payload["account_user_id"],
        }
        self.assertEqual(works[0].payload, payload)
        self.assertIsNotNone(payload["account_user_id"])

    async def test_a_ghost_is_searched_by_its_hint_and_its_found_songs_are_downloaded_named_as_it(self) -> None:
        # The ghost keeps its names and its external ids; the found song gives its length and its id, the one its source
        # is downloaded by
        await self.start_modules({FINDER_NAME: FakeFinderModule([build_found_hint("New", "new")])})
        recording = SongExternalId(provider="ghost.test", key_type="recording", external_id="r1", source="lister")
        ghost = SongHint(
            title="Ghost Song",
            artists=["Ada", "Bo"],
            album="Ghost Album",
            release_date="2001-02-03",
            duration=205,
            external_ids=[recording],
        )

        response = await self.client.request("QUERY", "/songs/found", json={"hint": ghost.to_payload()})

        self.assertEqual(response.status_code, 200, msg=response.text)
        song = response.json()["results"][0]["songs"][0]
        self.assertEqual(song["title"], "New")
        hint = song["hint"]
        self.assertEqual(hint["title"], "Ghost Song")
        self.assertEqual(hint["artists"], ["Ada", "Bo"])
        self.assertEqual(hint["album"], "Ghost Album")
        self.assertEqual(hint["release_date"], "2001-02-03")
        self.assertEqual(hint["duration"], 100)
        triples = []
        for external_id in hint["external_ids"]:
            triples.append((external_id["provider"], external_id["key_type"], external_id["external_id"]))
        self.assertEqual(triples, [(FAKE_KEY, "id", "new"), ("ghost.test", "recording", "r1")])

        added = await self.client.post("/downloads/add", json={"type": SOURCE_TYPE, "ref": song["source"]["ref"],
                                                              "hint": hint})

        self.assertEqual(added.status_code, 202, msg=added.text)
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.IMPORT], [], 50)
        self.assertEqual(works[0].payload["hint"], hint)

    async def test_a_search_without_a_title_nor_a_hint_is_refused(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([])})

        empty = await self.client.request("QUERY", "/songs/found", json={"title": " ", "artists": []})
        wrong = await self.client.request("QUERY", "/songs/found", json={"hint": {"title": "Ghost"}})

        self.assertEqual(empty.status_code, 422, msg=empty.text)
        self.assertEqual(wrong.status_code, 422, msg=wrong.text)

    async def test_a_hint_and_a_search_take_a_duration_with_decimals_and_the_hint_reader_refuses_a_boolean(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([build_found_hint("New", "new")])})
        ghost = SongHint(title="Ghost Song", artists=["Ada"], duration=185.4)

        by_hint = await self.client.request("QUERY", "/songs/found", json={"hint": ghost.to_payload()})
        search = {
            "title": "Wanted",
            "artists": ["Ada"],
            "duration": 185.4,
        }
        by_search = await self.client.request("QUERY", "/songs/found", json=search)

        self.assertEqual(by_hint.status_code, 200, msg=by_hint.text)
        self.assertEqual(by_search.status_code, 200, msg=by_search.text)
        self.assertEqual(read_song_hint(ghost.to_payload()).duration, 185.4)
        self.assertEqual(read_song_hint(SongHint(title="Whole", duration=185).to_payload()).duration, 185)
        with self.assertRaises(InvalidInputError):
            read_song_hint(SongHint(title="Boolean", duration=True).to_payload())

    async def test_a_download_with_a_hint_that_is_not_one_is_refused(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([])})
        body = {
            "type": SOURCE_TYPE,
            "ref": build_source("new")["ref"],
            "hint": {
                "title": "No more",
            },
        }

        response = await self.client.post("/downloads/add", json=body)

        self.assertEqual(response.status_code, 422, msg=response.text)

    async def test_a_hint_whose_title_variant_artists_or_duration_do_not_fit_a_song_is_refused(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([])})
        good = build_found_hint("New", "new").to_payload()
        wrongs = [
            {"title": None},
            {"title": "  "},
            {"title": "x" * 256},
            {"variant": "x" * 21},
            {"artists": "Ada"},
            {"artists": [7]},
            {"duration": "200"},
            {"duration": True},
        ]
        for wrong in wrongs:
            hint = dict(good)
            hint.update(wrong)
            body = {
                "type": SOURCE_TYPE,
                "ref": build_source("new")["ref"],
                "hint": hint,
            }

            response = await self.client.post("/downloads/add", json=body)

            self.assertEqual(response.status_code, 422, msg=f"{wrong}: {response.text}")
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_waiting_works([WorkType.DOWNLOAD], [], 50), [])

    async def test_the_found_route_needs_the_edit_permission(self) -> None:
        await self.start_modules({FINDER_NAME: FakeFinderModule([])})
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])

        found = await self.find_found()

        self.assertEqual(found.status_code, 403, msg=found.text)
