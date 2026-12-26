import ov_radio.testing.test_environment  # noqa: F401

import unittest
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from ov_radio.database.sessions import session_factory
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.testing.catalog_samples import create_artist
from ov_radio.testing.database_test_case import DatabaseTestCase

from ..tagging.catalog_saver import MUSICBRAINZ_PROVIDER, CatalogSaver

MODULE_NAME = "musicbrainz"


def make_info(artists: list[tuple[str, str]], album: dict[str, Any] | None = None) -> SimpleNamespace:
    # What the saver reads of a recording: its artists by MusicBrainz id and name, its album and genres
    artist_entries = []
    for musicbrainz_id, name in artists:
        artist_entries.append({"musicbrainz_id": musicbrainz_id, "name": name})
    return SimpleNamespace(recording_id="recording", artists=artist_entries, album=album, genres=[])


def make_album(musicbrainz_id: str, name: str, year: int | None, artists: list[tuple[str, str]]) -> dict[str, Any]:
    artist_entries = []
    for artist_id, artist_name in artists:
        artist_entries.append({"musicbrainz_id": artist_id, "name": artist_name})
    return {"musicbrainz_id": musicbrainz_id, "name": name, "year": year, "artists": artist_entries}


class TestCatalogSaver(DatabaseTestCase):
    # The saver finds its rows itself: by MusicBrainz id, then by name in a row without one; the services only save

    async def save_artists(self, infos: list[SimpleNamespace]) -> dict[str, int]:
        async with session_factory() as session:
            return await CatalogSaver(session, MODULE_NAME).save_artists(infos)

    async def save_albums(self, infos: list[SimpleNamespace]) -> dict[str, int]:
        async with session_factory() as session:
            saver = CatalogSaver(session, MODULE_NAME)
            artist_ids = await saver.save_artists(infos)
            return await saver.save_albums(infos, artist_ids)

    async def list_artists(self) -> list[tuple[int, str, list[str]]]:
        async with session_factory() as session:
            artist_ids = list(await session.scalars(select(Artist.id).order_by(Artist.id)))
            artists = await ArtistService(session).find_by_ids(artist_ids)
        rows = []
        for artist in sorted(artists, key=lambda row: row.id):
            musicbrainz_ids = []
            for external_id in artist.external_ids:
                if external_id.provider == MUSICBRAINZ_PROVIDER:
                    musicbrainz_ids.append(external_id.external_id)
            rows.append((artist.id, artist.name, musicbrainz_ids))
        return rows

    async def test_an_artist_renamed_by_hand_keeps_its_row_by_its_id(self) -> None:
        first = await self.save_artists([make_info([("hds", "Héroes del Silencio")])])
        async with session_factory() as session:
            await ArtistService(session).save([{"id": first["hds"], "name": "HDS"}])

        second = await self.save_artists([make_info([("hds", "Héroes del Silencio")])])

        self.assertEqual(second, first)
        self.assertEqual(await self.list_artists(), [(first["hds"], "HDS", ["hds"])])

    async def test_two_artists_of_the_same_name_and_other_ids_are_two_rows(self) -> None:
        first = await self.save_artists([make_info([("uk", "Nirvana")])])
        second = await self.save_artists([make_info([("us", "Nirvana")])])

        self.assertNotEqual(second["us"], first["uk"])
        self.assertEqual(await self.list_artists(), [
            (first["uk"], "Nirvana", ["uk"]),
            (second["us"], "Nirvana", ["us"]),
        ])

    async def test_an_artist_of_the_same_name_without_id_takes_it_once(self) -> None:
        artist_id = await create_artist("Nirvana")

        ids = await self.save_artists([make_info([("uk", "Nirvana"), ("us", "nirvana")])])

        self.assertEqual(ids["uk"], artist_id)
        self.assertNotEqual(ids["us"], artist_id)
        self.assertEqual(await self.list_artists(), [
            (artist_id, "Nirvana", ["uk"]),
            (ids["us"], "nirvana", ["us"]),
        ])

    async def test_an_album_is_its_release_group_else_its_name_and_first_artist(self) -> None:
        artist_id = await create_artist("Extremoduro")
        async with session_factory() as session:
            albums = await AlbumService(session).save([{"name": "Agila", "artist_ids": [artist_id]}])
        album_id = albums[0].id
        album = make_album("agila", "Ágila", 1996, [("extremoduro", "Extremoduro")])
        info = make_info([("extremoduro", "Extremoduro")], album)

        first = await self.save_albums([info])
        second = await self.save_albums([info])

        self.assertEqual(first, {"agila": album_id})
        self.assertEqual(second, first)
        async with session_factory() as session:
            album_ids = list(await session.scalars(select(Album.id)))
            saved = (await AlbumService(session).find_by_ids([album_id]))[0]
        self.assertEqual(album_ids, [album_id])
        self.assertEqual(saved.year, 1996)
        self.assertEqual([external_id.external_id for external_id in saved.external_ids], ["agila"])

    async def test_an_album_of_the_same_name_and_another_artist_is_a_new_row(self) -> None:
        other_id = await create_artist("Other")
        async with session_factory() as session:
            albums = await AlbumService(session).save([{"name": "Greatest Hits", "artist_ids": [other_id]}])
        album = make_album("hits", "Greatest Hits", None, [("queen", "Queen")])

        ids = await self.save_albums([make_info([("queen", "Queen")], album)])

        self.assertNotEqual(ids["hits"], albums[0].id)


if __name__ == "__main__":
    unittest.main()
