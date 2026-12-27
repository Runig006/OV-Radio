import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from typing import Any

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_finder import (
    LIBRARY_FOUND_LIMIT,
    find_library_song,
    find_wanted_source,
    list_found_songs,
    list_library_songs,
)
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.testing.catalog_samples import (
    SAMPLE_DURATION,
    create_artist,
    create_song,
    make_external_id,
    make_source_form,
    save_song_values,
)
from ov_radio.testing.database_test_case import DatabaseTestCase

FIRST_NAME = "fakefirst"
SECOND_NAME = "fakesecond"
DOWNLOAD_NAME = "fakedownload"
PROVIDER = "fakeprovider.test"
SOURCE_TYPE = "fakesource.test"
OTHER_TYPE = "nobody.test"
FIRST_ID = "first"
SECOND_ID = "second"
USER_ID = 1
MD5 = "0123456789abcdef0123456789abcdef"


def build_hint(title: str, external_ids: list[str], duration: int | None = SAMPLE_DURATION) -> SongHint:
    song_external_ids = []
    for external_id in external_ids:
        song_external_ids.append(SongExternalId(provider=PROVIDER, key_type="id", external_id=external_id, source=None))
    return SongHint(
        title=title,
        artists=["Ada"],
        duration=duration,
        external_ids=song_external_ids,
    )


def build_source(source_type: str, key: str) -> dict[str, Any]:
    return {
        "type": source_type,
        "ref": {
            "key": key,
        },
    }


class FakeFinderModule(Module):
    # Finds for each wanted song the songs it was given, each from its source, and remembers what it was asked for
    def __init__(self, found: list[tuple[SongHint, dict[str, Any]]]) -> None:
        self.found = found
        self.asked: list[SongHint] = []

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        found_sources = []
        for hint in hints:
            self.asked.append(hint)
            for found_hint, source in self.found:
                found_sources.append(FoundSource(hint, found_hint, source))
        return found_sources


class FailingFinderModule(Module):
    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        raise RuntimeError("The service is down")


class FakeDownloadModule(Module):
    # Takes the sources of its type; never asked in these tests
    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(SOURCE_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> bool | AsyncIterator[tuple[Song, bool]]:
        return False


class TestSongFinder(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Ada")

    # region Helpers

    async def create_stored_song(self, title: str, external_ids: list[str], file_status: FileStatus = FileStatus.PLACED,
                                 duration: int = SAMPLE_DURATION) -> int:
        items = []
        for external_id in external_ids:
            items.append(make_external_id(PROVIDER, "id", external_id))
        song_id = await create_song(title, self.artist_id, None, None, items)
        values = {
            "file_status": file_status,
            "duration": duration,
        }
        await save_song_values(song_id, values)
        return song_id

    async def start_modules(self, finders: list[Module]) -> None:
        names = [FIRST_NAME, SECOND_NAME]
        for index, finder in enumerate(finders):
            loaded = self.add_module(names[index], finder, priority=10 * (index + 1))
            await get_module_registry().start_module(loaded)
        download_loaded = self.add_module(DOWNLOAD_NAME, FakeDownloadModule(), priority=50)
        await get_module_registry().start_module(download_loaded)
        await self.register_settings()

    async def find_in_library(self, wanted: SongHint) -> Song | None:
        async with session_factory() as session:
            return await find_library_song(session, wanted)

    async def list_library(self, wanted: SongHint) -> list[Song]:
        async with session_factory() as session:
            return await list_library_songs(session, wanted)

    async def find_source(self, wanted: SongHint) -> FoundSource | None:
        async with session_factory() as session:
            return await find_wanted_source(session, wanted, USER_ID)

    async def list_found(self, wanted: SongHint) -> dict[str, Any]:
        async with session_factory() as session:
            return await list_found_songs(session, wanted, USER_ID)

    # endregion

    # region Library

    async def test_the_md5_of_the_file_alone_finds_it(self) -> None:
        song_id = await create_song("Other title", None)
        await save_song_values(song_id, {"file_status": FileStatus.PLACED, "md5": MD5})
        wanted = SongHint(title="Wanted", md5=MD5)

        found = await self.find_in_library(wanted)

        self.assertEqual(found.id, song_id)

    async def test_the_md5_of_a_file_that_is_not_there_does_not_find_it(self) -> None:
        song_id = await create_song("Other title", None)
        await save_song_values(song_id, {"file_status": FileStatus.MISSING, "md5": MD5})
        trashed_id = await create_song("Trashed", None)
        await save_song_values(trashed_id, {"file_status": FileStatus.PLACED, "md5": MD5, "deleted_at": utc_now()})

        self.assertIsNone(await self.find_in_library(SongHint(title="Wanted", md5=MD5)))

    async def test_two_external_ids_of_the_wanted_song_find_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [FIRST_ID, SECOND_ID])

        found = await self.find_in_library(build_hint("Another title", [FIRST_ID, SECOND_ID], None))

        self.assertEqual(found.id, song_id)

    async def test_one_external_id_and_the_text_find_it(self) -> None:
        await self.create_stored_song("Other", [], duration=100)
        song_id = await self.create_stored_song("Stored", [FIRST_ID])
        await self.create_stored_song("Stored", [])

        found = await self.find_in_library(build_hint("Stored", [FIRST_ID]))

        self.assertEqual(found.id, song_id)

    async def test_one_external_id_alone_does_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [FIRST_ID])

        self.assertIsNone(await self.find_in_library(build_hint("Another title", [FIRST_ID])))

    async def test_a_single_text_match_finds_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [])

        found = await self.find_in_library(build_hint(" STORED! ", []))

        self.assertEqual(found.id, song_id)

    async def test_two_text_matches_do_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [])
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find_in_library(build_hint("Stored", [])))

    async def test_a_duration_that_differs_by_five_seconds_still_finds_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [])

        found = await self.find_in_library(build_hint("Stored", [], SAMPLE_DURATION + 5))

        self.assertEqual(found.id, song_id)

    async def test_a_duration_that_differs_by_six_seconds_does_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find_in_library(build_hint("Stored", [], SAMPLE_DURATION + 6)))

    async def test_a_wanted_song_without_duration_does_not_find_it_by_text(self) -> None:
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find_in_library(build_hint("Stored", [], None)))

    async def test_a_song_whose_file_is_missing_is_not_found(self) -> None:
        await self.create_stored_song("Stored", [FIRST_ID, SECOND_ID], FileStatus.MISSING)

        self.assertIsNone(await self.find_in_library(build_hint("Stored", [FIRST_ID, SECOND_ID])))

    async def test_a_song_whose_file_is_on_its_way_is_found(self) -> None:
        song_id = await self.create_stored_song("Stored", [], FileStatus.REQUESTED)

        found = await self.find_in_library(build_hint("Stored", []))

        self.assertEqual(found.id, song_id)

    async def test_a_wanted_song_without_artists_skips_the_text(self) -> None:
        await self.create_stored_song("Stored", [])
        wanted = SongHint(title="Stored", duration=SAMPLE_DURATION)

        self.assertIsNone(await self.find_in_library(wanted))

    async def test_the_list_gives_the_songs_of_the_library_with_the_words_of_the_title_and_the_artist(self) -> None:
        song_id = await self.create_stored_song("Stored song", [], duration=100)
        await self.create_stored_song("Other", [])
        other_artist_id = await create_artist("Bob")
        await create_song("Stored song", other_artist_id)

        songs = await self.list_library(build_hint("stored", [], None))

        self.assertEqual([song.id for song in songs], [song_id])

    async def test_the_list_leaves_out_a_song_whose_file_is_missing(self) -> None:
        await self.create_stored_song("Stored", [], FileStatus.MISSING)
        song_id = await self.create_stored_song("Stored", [], FileStatus.REQUESTED)

        songs = await self.list_library(build_hint("Stored", []))

        self.assertEqual([song.id for song in songs], [song_id])

    async def test_the_list_gives_at_most_the_limit(self) -> None:
        for _ in range(LIBRARY_FOUND_LIMIT + 1):
            await self.create_stored_song("Stored", [])

        songs = await self.list_library(build_hint("Stored", []))

        self.assertEqual(len(songs), LIBRARY_FOUND_LIMIT)

    # endregion

    # region Same song

    def test_the_same_title_variant_and_one_artist_with_a_duration_five_seconds_off_are_the_same_song(self) -> None:
        found = build_hint(" STORED! ", [], SAMPLE_DURATION + 5)
        found.artists = ["Bob", "ADA"]

        self.assertTrue(build_hint("Stored", []).is_same_song(found))

    def test_a_duration_six_seconds_off_or_unknown_is_not_the_same_song(self) -> None:
        self.assertFalse(build_hint("Stored", []).is_same_song(build_hint("Stored", [], SAMPLE_DURATION + 6)))
        self.assertFalse(build_hint("Stored", []).is_same_song(build_hint("Stored", [], None)))

    def test_another_variant_or_artist_is_not_the_same_song(self) -> None:
        variant = build_hint("Stored", [])
        variant.variant = "nightcore"
        other_artist = build_hint("Stored", [])
        other_artist.artists = ["Bob"]

        self.assertFalse(build_hint("Stored", []).is_same_song(variant))
        self.assertFalse(build_hint("Stored", []).is_same_song(other_artist))

    def test_one_external_id_in_common_is_the_same_song_whatever_the_rest(self) -> None:
        self.assertTrue(build_hint("Stored", [FIRST_ID], None).is_same_song(build_hint("Other", [SECOND_ID, FIRST_ID], None)))

    # endregion

    # region Finders

    async def test_the_first_finder_that_found_the_same_song_ends_the_chain(self) -> None:
        wanted = build_hint("Wanted", [])
        first = FakeFinderModule([(build_hint("Another", []), build_source(SOURCE_TYPE, "another"))])
        second = FakeFinderModule([(build_hint("Wanted", [FIRST_ID]), build_source(SOURCE_TYPE, "wanted"))])
        await self.start_modules([first, second])

        found = await self.find_source(wanted)

        self.assertEqual(found.source, build_source(SOURCE_TYPE, "wanted"))
        self.assertIs(found.wanted, wanted)
        self.assertEqual(len(first.asked), 1)
        self.assertEqual(len(second.asked), 1)

    async def test_a_source_no_download_module_takes_is_left_out(self) -> None:
        first = FakeFinderModule([
            (build_hint("Wanted", []), build_source(OTHER_TYPE, "elsewhere")),
            (build_hint("Wanted", []), build_source(SOURCE_TYPE, "here")),
        ])
        await self.start_modules([first])

        found = await self.find_source(build_hint("Wanted", []))

        self.assertEqual(found.source, build_source(SOURCE_TYPE, "here"))

    async def test_a_found_song_with_an_external_id_of_the_wanted_one_is_it(self) -> None:
        first = FakeFinderModule([(build_hint("Other title", [FIRST_ID], None), build_source(SOURCE_TYPE, "by-id"))])
        await self.start_modules([first])

        found = await self.find_source(build_hint("Wanted", [FIRST_ID], None))

        self.assertEqual(found.source, build_source(SOURCE_TYPE, "by-id"))

    async def test_a_finder_that_fails_leaves_the_search_to_the_next_one(self) -> None:
        source = build_source(SOURCE_TYPE, "good")
        await self.start_modules([FailingFinderModule(), FakeFinderModule([(build_hint("Wanted", []), source)])])

        found = await self.find_source(build_hint("Wanted", []))

        self.assertEqual(found.source, source)

    async def test_nobody_finding_the_song_with_a_finder_that_failed_raises_its_error(self) -> None:
        await self.start_modules([FailingFinderModule(), FakeFinderModule([])])

        with self.assertRaisesRegex(RuntimeError, "The service is down"):
            await self.find_source(build_hint("Wanted", []))

    async def test_nobody_finding_the_song_answers_none(self) -> None:
        first = FakeFinderModule([])
        second = FakeFinderModule([(build_hint("Another", []), build_source(SOURCE_TYPE, "another"))])
        await self.start_modules([first, second])

        self.assertIsNone(await self.find_source(build_hint("Wanted", [])))

    async def test_without_a_running_finder_the_search_fails(self) -> None:
        await self.start_modules([])

        with self.assertRaisesRegex(InvalidInputError, "No running module finds songs"):
            await self.find_source(build_hint("Wanted", []))

    async def test_the_search_by_hand_gives_the_library_and_each_finder_with_the_song_the_library_has(self) -> None:
        library_id = await self.create_stored_song("Wanted", [])
        known_id = await self.create_stored_song("Known", [SECOND_ID])
        first = FakeFinderModule([
            (build_hint("Known", [SECOND_ID]), build_source(SOURCE_TYPE, "known")),
            (build_hint("New", [FIRST_ID]), build_source(SOURCE_TYPE, "new")),
            (build_hint("Elsewhere", []), build_source(OTHER_TYPE, "elsewhere")),
        ])
        await self.start_modules([first, FailingFinderModule()])

        answer = await self.list_found(build_hint("Wanted", [], None))

        library_ids = []
        for song in answer["library"]:
            library_ids.append(song.id)
        self.assertEqual(library_ids, [library_id])
        self.assertEqual(answer["answers"][0]["module"], FIRST_NAME)
        sources = []
        for found in answer["answers"][0]["found"]:
            sources.append(found.source["ref"]["key"])
        self.assertEqual(sources, ["known", "new"])
        self.assertEqual(answer["answers"][0]["songs"][0].id, known_id)
        self.assertIsNone(answer["answers"][0]["songs"][1])
        self.assertEqual(answer["answers"][1], {
            "module": SECOND_NAME,
            "error": "The service is down",
        })

    async def test_the_search_by_hand_gives_the_song_of_the_trash_that_has_a_found_one(self) -> None:
        song_id = await self.create_stored_song("Known", [FIRST_ID])
        values = {
            "deleted_at": utc_now(),
        }
        await save_song_values(song_id, values)
        first = FakeFinderModule([(build_hint("Known", [FIRST_ID]), build_source(SOURCE_TYPE, "known"))])
        await self.start_modules([first])

        answer = await self.list_found(build_hint("Known", [], None))

        song = answer["answers"][0]["songs"][0]
        self.assertEqual(song.id, song_id)
        self.assertIsNotNone(song.deleted_at)

    # endregion
