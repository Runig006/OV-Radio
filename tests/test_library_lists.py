import ov_radio.testing.test_environment  # noqa: F401

import unittest
from datetime import datetime
from typing import Any

from sqlalchemy.exc import InvalidRequestError

import ov_radio.models  # noqa: F401
from ov_radio.casts.searchable import fold_for_search
from ov_radio.database import session_factory
from ov_radio.models.base import Base
from ov_radio.models.song import Song
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase


class TestFoldForSearch(unittest.TestCase):

    def test_case_accents_and_punctuation_go(self) -> None:
        self.assertEqual(fold_for_search("Canción, ¡Ñandú!"), "cancion nandu")
        self.assertEqual(fold_for_search("  AC/DC  -  Back   in Black "), "ac dc back in black")
        self.assertEqual(fold_for_search(""), "")


class TestRelationships(unittest.TestCase):

    def test_every_relationship_raises_when_it_was_not_loaded(self) -> None:
        relationships = []
        for mapper in Base.registry.mappers:
            for relationship in mapper.relationships:
                relationships.append((mapper.class_.__name__, relationship.key, relationship.lazy))
        self.assertGreater(len(relationships), 10)
        for owner, key, lazy in relationships:
            self.assertEqual(lazy, "raise", msg=f"{owner}.{key}")


class TestLibraryLists(DatabaseTestCase):
    # The scroll of the lists: search, filters, sorts and the cursor

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.heroes_id = await create_artist("Héroes del Silencio")
        self.bunbury_id = await create_artist("Bunbury")
        self.album_id = await create_album("Senderos de traición", self.heroes_id, [])
        self.entre_id = await create_song("Entre dos tierras", self.heroes_id, self.album_id)
        self.maldito_id = await create_song("Maldito duende", self.heroes_id, self.album_id)
        self.lady_id = await create_song("Lady Blue", self.bunbury_id)
        self.alone_id = await create_song("Ángel caído")

    async def scroll_songs(self, search: str = "", filters: dict[str, Any] | None = None, sort: str | None = None,
                           direction: str = "asc", cursor: str | None = None, limit: int = 50) -> tuple[list[int], str | None, int]:
        if filters is None:
            filters = {}
        list_filter = {
            "search": search,
            "filters": filters,
            "sort": sort,
            "direction": direction,
        }
        page = {
            "cursor": cursor,
            "limit": limit,
        }
        async with session_factory() as session:
            result = await SongService(session).list_models(list_filter, page)
        song_ids = []
        for song in result["items"]:
            song_ids.append(song.id)
        return song_ids, result["next_cursor"], result["total"]

    async def list_rows(self, service_class: type, search: str, filters: dict[str, Any], sort: str | None,
                        direction: str) -> list[Any]:
        list_filter = {
            "search": search,
            "filters": filters,
            "sort": sort,
            "direction": direction,
        }
        async with session_factory() as session:
            result = await service_class(session).list_models(list_filter, {})
        return result["items"]

    async def test_songs_sort_by_title_without_accents_or_case(self) -> None:
        song_ids, next_cursor, total = await self.scroll_songs()
        self.assertEqual(song_ids, [self.alone_id, self.entre_id, self.lady_id, self.maldito_id])
        self.assertIsNone(next_cursor)
        self.assertEqual(total, 4)
        song_ids, next_cursor, total = await self.scroll_songs(direction="desc")
        self.assertEqual(song_ids, [self.maldito_id, self.lady_id, self.entre_id, self.alone_id])

    async def test_the_search_finds_every_word_in_the_title_the_artist_or_the_album(self) -> None:
        self.assertEqual((await self.scroll_songs("HEROES tierras"))[0], [self.entre_id])
        self.assertEqual((await self.scroll_songs("traicion"))[0], [self.entre_id, self.maldito_id])
        self.assertEqual((await self.scroll_songs("angel"))[0], [self.alone_id])
        self.assertEqual((await self.scroll_songs("bunbury blue"))[2], 1)
        self.assertEqual((await self.scroll_songs("nothing"))[2], 0)

    async def test_a_deleted_song_leaves_the_lists(self) -> None:
        await save_song_values(self.lady_id, {"deleted_at": datetime(2026, 1, 1)})
        song_ids, next_cursor, total = await self.scroll_songs()
        self.assertNotIn(self.lady_id, song_ids)
        self.assertEqual(total, 3)

    async def test_the_cursor_gives_every_row_once(self) -> None:
        # Same titles: the id breaks the tie, also between two stretches
        for number in range(5):
            await create_song("Same title")
        seen = []
        cursor = None
        while True:
            song_ids, cursor, total = await self.scroll_songs(sort="title", cursor=cursor, limit=2)
            seen.extend(song_ids)
            if cursor is None:
                break
        self.assertEqual(len(seen), 9)
        self.assertEqual(len(set(seen)), 9)
        self.assertEqual(total, 9)

    async def test_filters_of_the_songs(self) -> None:
        self.assertEqual((await self.scroll_songs(filters={"artist_ids": [self.bunbury_id]}))[0], [self.lady_id])
        self.assertEqual((await self.scroll_songs(filters={"album_ids": [self.album_id]}))[2], 2)
        self.assertEqual((await self.scroll_songs(filters={"without_artist": True}))[0], [self.alone_id])
        self.assertEqual((await self.scroll_songs(filters={"single": True}))[0], [self.alone_id, self.lady_id])
        await save_song_values(self.maldito_id, {"block_meta": True})
        self.assertEqual((await self.scroll_songs(filters={"blocked": True}))[0], [self.maldito_id])
        self.assertEqual((await self.scroll_songs(filters={"without_genre": True}))[2], 4)

    async def test_a_genre_takes_its_songs_out_of_without_genre(self) -> None:
        async with session_factory() as session:
            genres = await GenreService(session).save([{"name": "Rock"}])
        await save_song_values(self.entre_id, {"genre_ids": [genres[0].id]})
        song_ids = (await self.scroll_songs(filters={"genre_ids": [genres[0].id]}))[0]
        self.assertEqual(song_ids, [self.entre_id])
        self.assertNotIn(self.entre_id, (await self.scroll_songs(filters={"without_genre": True}))[0])

    async def test_wrong_filters_sorts_and_cursors_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "Song has no filter 'nope'"):
            await self.scroll_songs(filters={"nope": 1})
        with self.assertRaisesRegex(ValueError, "Song has no sort 'nope'"):
            await self.scroll_songs(sort="nope")
        with self.assertRaisesRegex(ValueError, "needs a year"):
            await self.scroll_songs(filters={"from_year": "1990"})
        with self.assertRaisesRegex(ValueError, "Invalid cursor"):
            await self.scroll_songs(cursor="garbage")

    async def test_artists_by_name_and_by_their_songs_that_are_not_deleted(self) -> None:
        await save_song_values(self.entre_id, {"deleted_at": datetime(2026, 1, 1)})
        await save_song_values(self.maldito_id, {"deleted_at": datetime(2026, 1, 1)})
        by_name = await self.list_rows(ArtistService, "", {}, "name", "asc")
        by_count = await self.list_rows(ArtistService, "", {}, "song_count", "desc")
        found = await self.list_rows(ArtistService, "heroes", {}, None, "asc")
        names = []
        for artist in by_name:
            names.append(artist.name)
        self.assertEqual(names, ["Bunbury", "Héroes del Silencio"])
        self.assertEqual(by_count[0].id, self.bunbury_id)
        self.assertEqual(by_count[0].song_count, 1)
        self.assertEqual(by_count[1].song_count, 0)
        self.assertEqual(len(found), 1)

    async def test_albums_of_an_artist_with_their_song_count(self) -> None:
        await create_album("Radical Sonora", self.bunbury_id, [])
        albums = await self.list_rows(AlbumService, "", {"artist_id": self.heroes_id}, "song_count", "desc")
        every = await self.list_rows(AlbumService, "", {}, "name", "asc")
        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0].song_count, 2)
        names = []
        for album in every:
            names.append(album.name)
        self.assertEqual(names, ["Radical Sonora", "Senderos de traición"])

    async def test_a_relation_that_was_not_loaded_raises(self) -> None:
        async with session_factory() as session:
            song = await session.get(Song, self.entre_id)
            with self.assertRaises(InvalidRequestError):
                song.artist_songs


if __name__ == "__main__":
    unittest.main()
