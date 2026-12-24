from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest

from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.testing.catalog_samples import SAMPLE_DURATION, create_artist, create_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase

from ..local_finder import FOUND_LIMIT, LocalFinder

PROVIDER = "fakeprovider.test"
FIRST_ID = "first"
SECOND_ID = "second"


class TestLocalFinder(DatabaseTestCase):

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

    def build_wanted(self, title: str, external_ids: list[str], duration: int | None = SAMPLE_DURATION) -> Song:
        # A temporary song, never saved: the artist is a name in its hint
        hint = {
            "artists": ["Ada"],
        }
        song_external_ids = []
        for external_id in external_ids:
            song_external_ids.append(SongExternalId(provider=PROVIDER, key_type="id", external_id=external_id))
        return Song(
            title=title,
            duration=duration,
            info_hint=hint,
            external_ids=song_external_ids,
        )

    async def find(self, wanted: Song) -> Song | None:
        async with session_factory() as session:
            return await LocalFinder(session).find_song(wanted)

    async def list_found(self, wanted: Song) -> list[Song]:
        async with session_factory() as session:
            return await LocalFinder(session).list_found_songs(wanted)

    async def add_found(self, found: Song) -> Song:
        async with session_factory() as session:
            return await LocalFinder(session).add_found_song(found)

    # endregion

    async def test_two_external_ids_of_the_wanted_song_find_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [FIRST_ID, SECOND_ID])

        found = await self.find(self.build_wanted("Another title", [FIRST_ID, SECOND_ID], None))

        self.assertEqual(found.id, song_id)

    async def test_one_external_id_and_the_text_find_it(self) -> None:
        await self.create_stored_song("Other", [], duration=100)
        song_id = await self.create_stored_song("Stored", [FIRST_ID])
        await self.create_stored_song("Stored", [])

        found = await self.find(self.build_wanted("Stored", [FIRST_ID]))

        self.assertEqual(found.id, song_id)

    async def test_one_external_id_alone_does_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [FIRST_ID])

        self.assertIsNone(await self.find(self.build_wanted("Another title", [FIRST_ID])))

    async def test_a_single_text_match_finds_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [])

        found = await self.find(self.build_wanted(" STORED! ", []))

        self.assertEqual(found.id, song_id)

    async def test_two_text_matches_do_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [])
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find(self.build_wanted("Stored", [])))

    async def test_a_duration_that_differs_by_five_seconds_still_finds_it(self) -> None:
        song_id = await self.create_stored_song("Stored", [])

        found = await self.find(self.build_wanted("Stored", [], SAMPLE_DURATION + 5))

        self.assertEqual(found.id, song_id)

    async def test_a_duration_that_differs_by_six_seconds_does_not_find_it(self) -> None:
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find(self.build_wanted("Stored", [], SAMPLE_DURATION + 6)))

    async def test_a_wanted_song_without_duration_does_not_find_it_by_text(self) -> None:
        await self.create_stored_song("Stored", [])

        self.assertIsNone(await self.find(self.build_wanted("Stored", [], None)))

    async def test_a_song_whose_file_is_missing_is_not_found(self) -> None:
        await self.create_stored_song("Stored", [FIRST_ID, SECOND_ID], FileStatus.MISSING)

        self.assertIsNone(await self.find(self.build_wanted("Stored", [FIRST_ID, SECOND_ID])))

    async def test_a_song_whose_file_is_on_its_way_is_found(self) -> None:
        song_id = await self.create_stored_song("Stored", [], FileStatus.REQUESTED)

        found = await self.find(self.build_wanted("Stored", []))

        self.assertEqual(found.id, song_id)

    async def test_a_wanted_song_without_artists_skips_the_text(self) -> None:
        await self.create_stored_song("Stored", [])
        wanted = Song(title="Stored", duration=SAMPLE_DURATION, info_hint=None, external_ids=[])

        self.assertIsNone(await self.find(wanted))

    async def test_the_list_gives_the_songs_of_the_library_with_the_words_of_the_title_and_the_artist(self) -> None:
        song_id = await self.create_stored_song("Stored song", [], duration=100)
        await self.create_stored_song("Other", [])
        other_artist_id = await create_artist("Bob")
        await create_song("Stored song", other_artist_id)

        songs = await self.list_found(self.build_wanted("stored", [], None))

        self.assertEqual([song.id for song in songs], [song_id])

    async def test_the_list_leaves_out_a_song_whose_file_is_missing(self) -> None:
        await self.create_stored_song("Stored", [], FileStatus.MISSING)
        song_id = await self.create_stored_song("Stored", [], FileStatus.REQUESTED)

        songs = await self.list_found(self.build_wanted("Stored", []))

        self.assertEqual([song.id for song in songs], [song_id])

    async def test_the_list_gives_at_most_the_limit(self) -> None:
        for _ in range(FOUND_LIMIT + 1):
            await self.create_stored_song("Stored", [])

        songs = await self.list_found(self.build_wanted("Stored", []))

        self.assertEqual(len(songs), FOUND_LIMIT)

    async def test_adding_a_found_song_gives_the_song_of_the_library(self) -> None:
        song_id = await self.create_stored_song("Stored", [])
        found = Song(id=song_id, title="Stored", external_ids=[])

        added = await self.add_found(found)

        self.assertEqual(added.id, song_id)

    async def test_adding_a_song_that_is_not_in_the_library_fails(self) -> None:
        found = Song(id=999, title="Stored", external_ids=[])

        with self.assertRaisesRegex(LookupError, "Song 999 does not exist"):
            await self.add_found(found)


if __name__ == "__main__":
    unittest.main()
