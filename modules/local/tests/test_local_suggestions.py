import ov_radio.testing.test_environment  # noqa: F401

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.genre import Genre
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import FileStatus
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context import ModuleContext
from ov_radio.testing.catalog_samples import create_artist, create_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase

from ..local_module import LocalModule


class TestLocalSuggestions(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Ada")
        self.other_artist_id = await create_artist("Bob")
        self.seed_id = await self.create_placed("Seed", self.artist_id)

    # region Helpers

    async def create_placed(self, title: str, artist_id: int | None, file_status: FileStatus = FileStatus.PLACED) -> int:
        song_id = await create_song(title, artist_id)
        await save_song_values(song_id, {"file_status": file_status})
        return song_id

    async def give_genre(self, name: str, song_ids: list[int]) -> None:
        async with session_factory() as session:
            genre = Genre(name=name)
            session.add(genre)
            await session.flush()
            for song_id in song_ids:
                session.add(GenreSong(genre_id=genre.id, song_id=song_id, sort=0))
            await session.commit()

    async def suggest_titles(self, limit: int = 10) -> list[str]:
        async with session_factory() as session:
            context = ModuleContext(session, {}, {}, None)
            hints = await LocalModule().suggest_songs([self.seed_id], limit, context)
        titles = []
        for hint in hints:
            titles.append(hint.title)
        return titles

    # endregion

    def test_the_module_suggests(self) -> None:
        self.assertTrue(LocalModule().has_capability(ModuleCapability.SUGGEST))

    async def test_the_songs_of_the_artist_come_first_and_then_the_ones_of_the_genre(self) -> None:
        same_artist_id = await self.create_placed("Same artist", self.artist_id)
        same_genre_id = await self.create_placed("Same genre", self.other_artist_id)
        await self.create_placed("Neither", self.other_artist_id)
        await self.give_genre("Ska", [self.seed_id, same_artist_id, same_genre_id])

        self.assertEqual(await self.suggest_titles(), ["Same artist", "Same genre"])
        self.assertEqual(await self.suggest_titles(1), ["Same artist"])

    async def test_a_song_that_cannot_be_played_or_is_in_the_trash_is_not_suggested(self) -> None:
        await self.create_placed("Requested", self.artist_id, FileStatus.REQUESTED)
        await self.create_placed("Failed", self.artist_id, FileStatus.FAILED)
        deleted_id = await self.create_placed("Deleted", self.artist_id)
        await save_song_values(deleted_id, {"deleted_at": utc_now()})

        self.assertEqual(await self.suggest_titles(), [])

    async def test_each_suggestion_has_the_artists_the_external_ids_and_the_md5_of_its_song(self) -> None:
        song_id = await create_song("Same artist", self.artist_id, external_ids=[make_external_id("youtube.com", "id", "abc")])
        values = {
            "file_status": FileStatus.PLACED,
            "duration": 200,
            "md5": "0123456789abcdef0123456789abcdef",
        }
        await save_song_values(song_id, values)

        async with session_factory() as session:
            hints = await LocalModule().suggest_songs([self.seed_id], 10, ModuleContext(session, {}, {}, None))

        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0].artists, ["Ada"])
        self.assertEqual(hints[0].duration, 200)
        self.assertEqual([(item.provider, item.key_type, item.external_id) for item in hints[0].external_ids],
                         [("youtube.com", "id", "abc")])
        self.assertEqual(hints[0].md5, "0123456789abcdef0123456789abcdef")

    async def test_several_seeds_suggest_the_songs_of_all_of_them_and_none_of_the_seeds(self) -> None:
        other_seed_id = await self.create_placed("Other seed", self.other_artist_id)
        await self.create_placed("Same artist", self.artist_id)
        await self.create_placed("Other artist", self.other_artist_id)

        async with session_factory() as session:
            hints = await LocalModule().suggest_songs([self.seed_id, other_seed_id], 10, ModuleContext(session, {}, {}, None))

        self.assertEqual(sorted(hint.title for hint in hints), ["Other artist", "Same artist"])

    async def test_a_seed_without_artist_nor_genre_suggests_nothing(self) -> None:
        self.seed_id = await self.create_placed("Unknown", None)
        await self.create_placed("Another unknown", None)

        self.assertEqual(await self.suggest_titles(), [])
