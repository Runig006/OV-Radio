import ov_radio.testing.test_environment  # noqa: F401

from typing import Any
from unittest.mock import patch

from ov_radio.controllers.http.library.song_controller import SongController
from ov_radio.database import session_factory
from ov_radio.models.song import Song
from ov_radio.models.user import User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, find_song, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase

FIRST_NAME = "fakefinder"
SECOND_NAME = "fakelater"
PLAIN_NAME = "fakeplain"
FAKE_KEY = "fakefinder.test"


class FakeFindModule(Module):
    # Finds songs: answers one candidate of its key and remembers the songs it was given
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

    def __init__(self) -> None:
        self.searched: list[Song] = []
        self.picks: list[tuple[int, str, str, str]] = []

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    async def find_song_candidates(self, song: Song, call: ModuleCall) -> list[SongCandidate]:
        self.searched.append(song)
        candidate = SongCandidate(
            provider=FAKE_KEY,
            key_type="id",
            external_id="abc",
            title="Song",
            artists=[],
            album=None,
            year=None,
            duration=None,
            note=None,
        )
        return [candidate]

    async def pick_song_candidate(self, song: Song, provider: str, key_type: str, external_id: str,
                                  call: ModuleCall) -> None:
        self.picks.append((song.id, provider, key_type, external_id))


class FailingFindModule(FakeFindModule):
    # Finds songs, but its service does not answer
    async def find_song_candidates(self, song: Song, call: ModuleCall) -> list[SongCandidate]:
        self.searched.append(song)
        raise ValueError("Service does not answer: status 503")


class PlainModule(Module):
    # Does nothing: it does not find songs
    pass


class TestSongCandidates(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {FAKE_KEY: ExternalKey(FAKE_KEY, FakeFindModule.EXTERNAL_KEYS[FAKE_KEY])}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.first = FakeFindModule()
        self.second = FakeFindModule()
        self.first_loaded = self.add_module(FIRST_NAME, self.first, priority=10)
        self.second_loaded = self.add_module(SECOND_NAME, self.second, priority=20)
        self.plain_loaded = self.add_module(PLAIN_NAME, PlainModule(), priority=5)
        for loaded in (self.first_loaded, self.second_loaded, self.plain_loaded):
            await get_module_registry().start_module(loaded)
        await self.register_settings()
        self.artist_id = await create_artist("Ada")
        self.song_id = await create_song("Song", self.artist_id)

    # region Helpers

    async def find(self, song_id: int, module: str | None = None, title: str | None = None,
                   artist_ids: list[int] | None = None, artist: str | None = None, album_id: int | None = None,
                   album: str | None = None) -> list[dict[str, Any]]:
        async with session_factory() as session:
            return await SongController().find_song_candidates(id=song_id, module=module, title=title,
                                                               artist_ids=artist_ids, artist=artist, album_id=album_id,
                                                               album=album, session=session)

    async def pick(self, song_id: int, module: str, provider: str, key_type: str, external_id: str) -> dict[str, int]:
        async with session_factory() as session:
            return await SongController().pick_song_candidate(id=song_id, module=module, provider=provider,
                                                              key_type=key_type, external_id=external_id,
                                                              session=session, user=self.build_caller())

    def build_caller(self) -> User:
        return User(id=1, name="caller", password="test", permissions=[])

    async def find_meta_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 50)

    # endregion

    async def test_only_the_modules_that_find_are_listed(self) -> None:
        names = []
        for module in get_module_registry().get_modules_with(ModuleCapability.FIND_META):
            names.append(module.name)
        self.assertEqual(names, [FIRST_NAME, SECOND_NAME])

    async def test_without_a_module_every_one_searches_the_one_with_more_weight_first(self) -> None:
        answer = await self.find(self.song_id)

        names = []
        for entry in answer:
            names.append(entry["module"])
            self.assertEqual(len(entry["candidates"]), 1)
            self.assertIsNone(entry["error"])
        self.assertEqual(names, [FIRST_NAME, SECOND_NAME])
        self.assertEqual(self.first.searched[0].id, self.song_id)
        self.assertEqual(self.second.searched[0].id, self.song_id)

    async def test_with_a_module_only_that_one_searches(self) -> None:
        answer = await self.find(self.song_id, SECOND_NAME)

        self.assertEqual(len(answer), 1)
        self.assertEqual(answer[0]["module"], SECOND_NAME)
        self.assertEqual(self.first.searched, [])

    async def test_a_module_that_fails_answers_its_error_and_the_others_still_answer(self) -> None:
        failing = FailingFindModule()
        failing_loaded = self.add_module("fakefailing", failing, priority=5)
        await get_module_registry().start_module(failing_loaded)

        answer = await self.find(self.song_id)

        self.assertEqual(answer[0], {
            "module": "fakefailing",
            "candidates": [],
            "error": "Service does not answer: status 503",
        })
        self.assertEqual(answer[1]["module"], FIRST_NAME)
        self.assertIsNone(answer[1]["error"])
        self.assertEqual(len(answer[1]["candidates"]), 1)
        self.assertEqual(answer[2]["module"], SECOND_NAME)
        self.assertEqual(len(answer[2]["candidates"]), 1)

    async def test_the_candidates_are_dicts_without_is_match(self) -> None:
        answer = await self.find(self.song_id)

        self.assertEqual(sorted(answer[0]["candidates"][0].keys()), [
            "album", "artists", "duration", "external_id", "key_type", "note", "provider", "title", "url", "year",
        ])

    async def test_a_candidate_has_the_url_its_key_builds_from_its_id(self) -> None:
        answer = await self.find(self.song_id)

        self.assertEqual(answer[0]["candidates"][0]["url"], "https://fake.test/abc")

    async def test_nothing_written_searches_the_song_as_it_is(self) -> None:
        await self.find(self.song_id)

        searched = self.first.searched[0]
        names = []
        for artist_song in searched.artist_songs:
            names.append(artist_song.artist.name)
        self.assertEqual(names, ["Ada"])

    async def test_a_written_title_and_artist_make_a_temporary_song_that_is_not_saved(self) -> None:
        await self.find(self.song_id, SECOND_NAME, " Title ", None, "Written Artist", None, "Written Album")

        searched = self.second.searched[0]
        self.assertEqual(searched.title, "Title")
        self.assertEqual(searched.artist_songs, [])
        self.assertEqual(searched.info_hint, {
            "title": "Title",
            "artists": ["Written Artist"],
            "album": "Written Album",
        })
        saved = await find_song(self.song_id)
        self.assertEqual(saved.title, "Song")
        self.assertIsNone(saved.info_hint)

    async def test_existing_artists_are_the_artists_of_the_temporary_song(self) -> None:
        bo_id = await create_artist("Bo")

        await self.find(self.song_id, FIRST_NAME, None, [bo_id, self.artist_id])

        searched = self.first.searched[0]
        names = []
        primaries = []
        for artist_song in searched.artist_songs:
            names.append(artist_song.artist.name)
            primaries.append(artist_song.is_primary)
        self.assertEqual(names, ["Bo", "Ada"])
        self.assertEqual(primaries, [True, False])
        self.assertNotIn("artists", searched.info_hint)

    async def test_an_existing_album_is_the_album_of_the_temporary_song(self) -> None:
        album_id = await create_album("Album", self.artist_id, [])

        await self.find(self.song_id, FIRST_NAME, None, None, None, album_id, None)

        searched = self.first.searched[0]
        self.assertEqual(searched.get_primary_album().name, "Album")
        self.assertEqual(searched.artist_songs, [])

    async def test_a_missing_artist_or_album_fails_the_call(self) -> None:
        with self.assertRaisesRegex(LookupError, "Artist 999999 does not exist"):
            await self.find(self.song_id, FIRST_NAME, None, [999999])
        with self.assertRaisesRegex(LookupError, "Album 999999 does not exist"):
            await self.find(self.song_id, FIRST_NAME, None, None, None, 999999, None)
        self.assertEqual(self.first.searched, [])

    async def test_a_missing_song_fails_the_call(self) -> None:
        with self.assertRaisesRegex(LookupError, "Song 999999 does not exist"):
            await self.find(999999)
        self.assertEqual(self.first.searched, [])

    async def test_a_blocked_song_is_not_searched(self) -> None:
        await save_song_values(self.song_id, {"block_meta": True})

        with self.assertRaisesRegex(ValueError, "is deleted or has its metadata blocked"):
            await self.find(self.song_id)
        self.assertEqual(self.first.searched, [])

    async def test_a_pick_goes_to_its_module_with_the_song_and_to_meta(self) -> None:
        answer = await self.pick(self.song_id, FIRST_NAME, FAKE_KEY, "id", "abc")

        self.assertEqual(answer, {"queued": 1})
        self.assertEqual(self.first.picks, [(self.song_id, FAKE_KEY, "id", "abc")])
        works = await self.find_meta_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].payload, {"song_ids": [self.song_id], "modules": []})

    async def test_a_pick_of_a_blocked_song_is_refused(self) -> None:
        await save_song_values(self.song_id, {"block_meta": True})

        with self.assertRaisesRegex(ValueError, "has its metadata blocked"):
            await self.pick(self.song_id, FIRST_NAME, FAKE_KEY, "id", "abc")
        self.assertEqual(self.first.picks, [])

    async def test_a_pick_of_a_key_the_module_does_not_have_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "fakefinder does not write other.test ids"):
            await self.pick(self.song_id, FIRST_NAME, "other.test", "id", "abc")
        self.assertEqual(self.first.picks, [])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_a_pick_of_a_key_type_the_key_does_not_have_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "fakefinder does not write fakefinder.test ids of the type other"):
            await self.pick(self.song_id, FIRST_NAME, FAKE_KEY, "other", "abc")
        self.assertEqual(self.first.picks, [])
        self.assertEqual(await self.find_meta_works(), [])

    async def test_a_switched_off_or_plain_module_does_not_search(self) -> None:
        await get_module_registry().stop_module(self.second_loaded)

        with self.assertRaisesRegex(ValueError, "fakelater is not a running module that finds songs"):
            await self.find(self.song_id, SECOND_NAME)
        with self.assertRaisesRegex(ValueError, "fakeplain is not a running module that finds songs"):
            await self.find(self.song_id, PLAIN_NAME)

