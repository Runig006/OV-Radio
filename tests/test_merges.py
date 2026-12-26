from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from datetime import datetime
from typing import Any

from sqlalchemy import select

from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.artist import Artist
from ov_radio.models.not_duplicate import NotDuplicate
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.not_duplicate_service import NotDuplicateService
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, make_external_id
from ov_radio.testing.http_test_case import HttpTestCase


async def save_rows(service_class: type, items: list[dict[str, Any]]) -> list[Any]:
    async with session_factory() as session:
        return await service_class(session).save(items)


async def find_rows(service_class: type, ids: list[int]) -> dict[int, Any]:
    async with session_factory() as session:
        rows = await service_class(session).find_by_ids(ids)
    return {row.id: row for row in rows}


async def merge(service_class: type, into_id: int, ids: list[int]) -> None:
    async with session_factory() as session:
        await service_class(session).merge(into_id, ids)


async def add_not_duplicate(kind: str, first_id: int, second_id: int) -> None:
    async with session_factory() as session:
        session.add(NotDuplicate(kind=kind, first_id=first_id, second_id=second_id))
        await session.commit()


async def list_not_duplicates() -> list[tuple[str, int, int]]:
    async with session_factory() as session:
        rows = await session.scalars(select(NotDuplicate).order_by(NotDuplicate.id))
        return [(row.kind, row.first_id, row.second_id) for row in rows]


async def list_duplicates(service_class: type, page: dict[str, Any] | None = None) -> dict[str, Any]:
    async with session_factory() as session:
        result = await service_class(session).list_duplicates(page or {})
    pairs = [(item["first"].id, item["second"].id) for item in result["items"]]
    return {"pairs": pairs, "total": result["total"]}


class TestMerges(HttpTestCase):
    # merge(into_id, ids) moves everything of the rows of ids to the one of into_id in one transaction, without looking
    # at their external ids; the duplicates are found by name or title and aliases only

    async def test_artists_merge_into_one_with_their_songs_albums_ids_names_and_image(self) -> None:
        into_id = await create_artist("Héroes del Silencio")
        hds_id = await create_artist("HDS")
        other_id = await create_artist("Heroes")
        await save_rows(ArtistService, [
            {"id": hds_id, "aliases": ["Héroes"], "external_ids": [make_external_id("musicbrainz.org", "artist", "x")]},
            {"id": other_id, "external_ids": [make_external_id("musicbrainz.org", "artist", "y")]},
        ])
        album_id = await create_album("Avalancha", hds_id, [])
        alone_id = await create_song("Entre dos tierras", hds_id, album_id)
        # A song credited to both keeps one link, primary as the removed one was
        both_id = await create_song("Maldito duende", hds_id)
        await save_rows(SongService, [{"id": both_id, "artists": [
            {"artist_id": hds_id, "is_primary": True},
            {"artist_id": into_id, "is_primary": False},
        ]}])
        await add_not_duplicate("artists", into_id, other_id)
        await add_not_duplicate("artists", hds_id, other_id)

        await merge(ArtistService, into_id, [hds_id, other_id])

        artists = await find_rows(ArtistService, [into_id, hds_id, other_id])
        self.assertEqual(list(artists), [into_id])
        into = artists[into_id]
        self.assertEqual(into.aliases, ["HDS", "Héroes"])
        self.assertEqual(into.aliases_searchable, "|hds|heroes|")
        self.assertEqual([external_id.external_id for external_id in into.external_ids], ["x", "y"])
        songs = await find_rows(SongService, [alone_id, both_id])
        for song_id in (alone_id, both_id):
            links = [(link.artist_id, link.is_primary) for link in songs[song_id].artist_songs]
            self.assertEqual(links, [(into_id, True)])
        albums = await find_rows(AlbumService, [album_id])
        self.assertEqual([link.artist_id for link in albums[album_id].album_artists], [into_id])
        self.assertEqual(await list_not_duplicates(), [])

    async def test_a_merge_of_nothing_into_itself_or_of_a_missing_row_changes_nothing(self) -> None:
        artist_id = await create_artist("Uno")
        other_id = await create_artist("Otro")
        with self.assertRaisesRegex(InvalidInputError, "cannot be merged into itself"):
            await merge(ArtistService, artist_id, [other_id, artist_id])
        with self.assertRaisesRegex(InvalidInputError, "Nothing to merge"):
            await merge(ArtistService, artist_id, [])
        with self.assertRaisesRegex(NotFoundError, "Artist 999 does not exist"):
            await merge(ArtistService, artist_id, [other_id, 999])
        self.assertEqual(sorted(await find_rows(ArtistService, [artist_id, other_id])), [artist_id, other_id])

    async def test_albums_merge_with_their_songs_artists_year_and_cover(self) -> None:
        first_artist_id = await create_artist("Uno")
        second_artist_id = await create_artist("Dos")
        into_id = await create_album("Disco", first_artist_id, [])
        removed_id = await create_album("Disco (Remaster)", second_artist_id, [])
        await save_rows(AlbumService, [{"id": removed_id, "year": 1999}])
        song_id = await create_song("Canción", first_artist_id, removed_id)

        await merge(AlbumService, into_id, [removed_id])

        albums = await find_rows(AlbumService, [into_id, removed_id])
        self.assertEqual(list(albums), [into_id])
        into = albums[into_id]
        self.assertEqual(into.year, 1999)
        self.assertEqual(into.aliases, ["Disco (Remaster)"])
        self.assertEqual([link.artist_id for link in into.album_artists], [first_artist_id, second_artist_id])
        song = (await find_rows(SongService, [song_id]))[song_id]
        album_song = song.get_primary_album_song()
        self.assertEqual((album_song.album_id, album_song.disc, album_song.track), (into_id, 1, 1))

    async def test_genres_merge_with_their_songs_and_names(self) -> None:
        genres = await save_rows(GenreService, [{"name": "Rock"}, {"name": "Roca"}])
        song_id = await create_song("Canción")
        await save_rows(SongService, [{"id": song_id, "genre_ids": [genres[1].id]}])

        await merge(GenreService, genres[0].id, [genres[1].id])

        found = await find_rows(GenreService, [genres[0].id, genres[1].id])
        self.assertEqual(list(found), [genres[0].id])
        self.assertEqual(found[genres[0].id].aliases, ["Roca"])
        song = (await find_rows(SongService, [song_id]))[song_id]
        self.assertEqual([link.genre_id for link in song.genre_songs], [genres[0].id])

    async def test_songs_merge_with_their_ids_and_titles_and_their_rows_are_deleted(self) -> None:
        artist_id = await create_artist("Artista")
        other_id = await create_artist("Otro")
        into_id = await create_song("Canción", artist_id, external_ids=[make_external_id("youtube.com", "id", "a")])
        removed_id = await create_song("Canción (Official Video)", other_id,
                                       external_ids=[make_external_id("youtube.com", "id", "b")])

        await merge(SongService, into_id, [removed_id])

        songs = await find_rows(SongService, [into_id, removed_id])
        into = songs[into_id]
        self.assertEqual(into.aliases, ["Canción (Official Video)"])
        self.assertEqual([external_id.external_id for external_id in into.external_ids], ["a", "b"])
        self.assertEqual([link.artist_id for link in into.artist_songs], [artist_id])
        self.assertNotIn(removed_id, songs)
        with self.assertRaisesRegex(NotFoundError, f"Song {removed_id} does not exist"):
            await merge(SongService, into_id, [removed_id])

    async def test_a_song_is_permanent_after_a_merge_when_any_of_them_was(self) -> None:
        soon = datetime(2030, 1, 1)
        later = datetime(2030, 1, 2)
        cases = [
            (soon, None, None),
            (None, soon, None),
            (soon, later, later),
            (later, soon, later),
        ]
        for into_expiry, removed_expiry, expected in cases:
            with self.subTest(into_expiry=into_expiry, removed_expiry=removed_expiry):
                into_id = await create_song("Una")
                removed_id = await create_song("Otra")
                await save_rows(SongService, [
                    {"id": into_id, "expires_at": into_expiry},
                    {"id": removed_id, "expires_at": removed_expiry},
                ])

                await merge(SongService, into_id, [removed_id])

                songs = await find_rows(SongService, [into_id])
                self.assertEqual(songs[into_id].expires_at, expected)

    async def test_artists_are_duplicates_by_name_or_alias_but_the_pairs_said_not_to_be(self) -> None:
        nirvana_id = await create_artist("Nirvana")
        other_nirvana_id = await create_artist("NIRVANA")
        third_nirvana_id = await create_artist("nirvana!")
        hds_id = await create_artist("HDS")
        heroes_id = await create_artist("Héroes del Silencio")
        await create_artist("Extremoduro")
        await save_rows(ArtistService, [{"id": hds_id, "aliases": ["Heroes del Silencio"]}])
        await add_not_duplicate("artists", nirvana_id, third_nirvana_id)

        result = await list_duplicates(ArtistService)

        self.assertEqual(result["pairs"], [
            (nirvana_id, other_nirvana_id),
            (other_nirvana_id, third_nirvana_id),
            (hds_id, heroes_id),
        ])
        self.assertEqual(result["total"], 3)
        page = await list_duplicates(ArtistService, {"offset": 1, "limit": 1})
        self.assertEqual(page, {"pairs": [(other_nirvana_id, third_nirvana_id)], "total": 3})

    async def test_albums_and_songs_are_duplicates_only_with_the_same_artist(self) -> None:
        artist_id = await create_artist("Uno")
        other_id = await create_artist("Otro")
        album_id = await create_album("Grandes éxitos", artist_id, [])
        same_album_id = await create_album("Grandes Exitos", artist_id, [])
        await create_album("Grandes éxitos", other_id, [])
        song_id = await create_song("Intro", artist_id)
        same_song_id = await create_song("intro", artist_id)
        await create_song("Intro", other_id)
        sped_up_id = await create_song("Intro", artist_id)
        await save_rows(SongService, [{"id": sped_up_id, "variant": "sped_up"}])

        self.assertEqual((await list_duplicates(AlbumService))["pairs"], [(album_id, same_album_id)])
        self.assertEqual((await list_duplicates(SongService))["pairs"], [(song_id, same_song_id)])

    async def test_the_search_finds_a_row_by_its_aliases(self) -> None:
        hds_id = await create_artist("HDS")
        await create_artist("Otro")
        await save_rows(ArtistService, [{"id": hds_id, "aliases": ["Héroes del Silencio"]}])
        async with session_factory() as session:
            result = await ArtistService(session).list_models({"search": "heroes silencio"}, {})
        self.assertEqual([artist.id for artist in result["items"]], [hds_id])

    async def test_merge_and_duplicates_over_http(self) -> None:
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])
        into_id = await create_artist("Nirvana")
        removed_id = await create_artist("nirvana")

        response = await self.client.request("QUERY", "/artists/duplicates", json={"page": {"limit": 10}})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual((body["items"][0]["first"]["id"], body["items"][0]["second"]["id"]), (into_id, removed_id))

        response = await self.client.post("/artists/merge", json={"into": into_id, "ids": [removed_id]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], into_id)
        self.assertEqual(response.json()["aliases"], [])
        async with session_factory() as session:
            self.assertEqual(list(await session.scalars(select(Artist.id))), [into_id])

        response = await self.client.post("/artists/merge", json={"into": into_id, "ids": [into_id]})
        self.assertEqual(response.status_code, 422, response.text)

    async def test_a_pair_said_not_to_be_the_same_is_saved_once_lower_id_first(self) -> None:
        first_id = await create_artist("Nirvana")
        second_id = await create_artist("nirvana")

        saved = await save_rows(NotDuplicateService, [{"kind": "artists", "first_id": second_id, "second_id": first_id}])
        again = await save_rows(NotDuplicateService, [
            {"kind": "artists", "first_id": first_id, "second_id": second_id},
            {"kind": "artists", "first_id": second_id, "second_id": first_id},
        ])

        self.assertEqual([row.id for row in again], [saved[0].id, saved[0].id])
        self.assertEqual(await list_not_duplicates(), [("artists", first_id, second_id)])
        self.assertEqual((await list_duplicates(ArtistService))["pairs"], [])

    async def test_a_pair_needs_two_rows_of_a_known_kind(self) -> None:
        artist_id = await create_artist("Nirvana")
        wrong_items = [
            {"kind": "artists", "first_id": artist_id, "second_id": artist_id},
            {"kind": "users", "first_id": artist_id, "second_id": artist_id + 1},
            {"kind": "artists", "first_id": artist_id, "second_id": "2"},
            {"id": 1, "kind": "artists", "first_id": artist_id, "second_id": artist_id + 1},
        ]
        for item in wrong_items:
            with self.subTest(item=item), self.assertRaises(InvalidInputError):
                await save_rows(NotDuplicateService, [item])
        with self.assertRaises(NotFoundError):
            await save_rows(NotDuplicateService, [{"kind": "artists", "first_id": artist_id, "second_id": artist_id + 1}])
        self.assertEqual(await list_not_duplicates(), [])

    async def test_a_deleted_row_takes_its_pairs_with_it(self) -> None:
        first_id = await create_artist("Nirvana")
        second_id = await create_artist("nirvana")
        album_id = await create_album("Nevermind", first_id, [])
        other_album_id = await create_album("Nevermind", first_id, [])
        await add_not_duplicate("artists", first_id, second_id)
        await add_not_duplicate("albums", album_id, other_album_id)

        async with session_factory() as session:
            await ArtistService(session).delete([second_id])

        self.assertEqual(await list_not_duplicates(), [("albums", album_id, other_album_id)])

    async def test_pairs_over_http(self) -> None:
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])
        first_id = await create_artist("Nirvana")
        second_id = await create_artist("nirvana")

        response = await self.client.post("/not-duplicates/save", json=[
            {"kind": "artists", "first_id": second_id, "second_id": first_id},
        ])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()[0]["first_id"], response.json()[0]["second_id"]), (first_id, second_id))

        response = await self.client.request("QUERY", "/artists/duplicates", json={})
        self.assertEqual(response.json(), {"items": [], "total": 0})

        response = await self.client.post("/not-duplicates/save", json=[{"kind": "artists", "first_id": first_id}])
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
