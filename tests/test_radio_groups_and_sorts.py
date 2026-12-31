from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from typing import Any

from ov_radio.database.sessions import session_factory
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.testing.catalog_samples import (
    build_added_answer,
    build_ids_filter,
    create_album,
    create_artist,
    create_song,
    save_song_values,
)
from ov_radio.testing.http_test_case import HttpTestCase


class TestRadioGroupsAndSorts(HttpTestCase):
    # The songs of an album or a genre put in a radio by a filter, in the order of its sort; and a queue put in another
    # order, the song that is on first

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.maker_id = await self.create_user("maker", [Permission.LIBRARY_VIEW])
        self.stranger_id = await self.create_user("stranger", [Permission.LIBRARY_VIEW])
        self.artist_id = await create_artist("Band")

    # region Helpers

    async def make_album(self, name: str, year: int) -> int:
        album_id = await create_album(name, self.artist_id, [])
        item = {
            "id": album_id,
            "year": year,
        }
        async with session_factory() as session:
            await AlbumService(session).save([item])
        return album_id

    async def make_song(self, title: str, album_id: int | None, track: int | None) -> int:
        song_id = await create_song(title, self.artist_id)
        if album_id is not None:
            album_entry = {
                "album_id": album_id,
                "disc": 1,
                "track": track,
                "is_primary": True,
            }
            await save_song_values(song_id, {"albums": [album_entry]})
        return song_id

    async def make_empty_radio(self) -> int:
        await self.log_in("maker")
        response = await self.client.post("/radios/save", json=[{"name": "Mix"}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    async def make_radio(self, song_ids: list[int]) -> int:
        # One song at a time, so the queue keeps the order of the ids given
        radio_id = await self.make_empty_radio()
        for song_id in song_ids:
            response = await self.add_by_filter(radio_id, build_ids_filter([song_id]))
            self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

    async def add_by_filter(self, radio_id: int, list_filter: dict[str, Any]) -> Any:
        body = {
            "id": radio_id,
            "filter": list_filter,
        }
        return await self.client.post("/radios/songs/add", json=body)

    async def post_sort(self, radio_id: int, order: str) -> Any:
        body = {
            "id": radio_id,
            "order": order,
        }
        return await self.client.post("/radios/songs/sort", json=body)

    async def sort_queue(self, radio_id: int, order: str) -> None:
        response = await self.post_sort(radio_id, order)
        self.assertEqual(response.status_code, 200, msg=response.text)

    async def read_queue_items(self, radio_id: int) -> list[dict[str, Any]]:
        response = await self.client.request("QUERY", "/radios/songs", json={"id": radio_id})
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()["items"]

    async def read_queue(self, radio_id: int) -> list[int]:
        ids = []
        for item in await self.read_queue_items(radio_id):
            ids.append(item["id"])
        return ids

    # endregion

    async def test_an_album_filter_sorted_by_track_goes_in_by_the_tracklist_put_by_hand(self) -> None:
        album_id = await self.make_album("First", 2000)
        third = await self.make_song("Third", album_id, 3)
        first = await self.make_song("First", album_id, 1)
        second = await self.make_song("Second", album_id, 2)
        await self.make_song("Other album", None, None)
        radio_id = await self.make_empty_radio()
        list_filter = {
            "filters": {
                "album_ids": [album_id],
            },
            "sort": "track",
        }

        response = await self.add_by_filter(radio_id, list_filter)

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), build_added_answer(3, 3))
        items = await self.read_queue_items(radio_id)
        ids = []
        for item in items:
            ids.append(item["id"])
            self.assertEqual(item["radio_origin"], int(RadioSongOrigin.HAND))
        self.assertEqual(ids, [first, second, third])

    async def test_the_track_sort_needs_one_album_in_the_filter(self) -> None:
        first_album_id = await self.make_album("First", 2000)
        second_album_id = await self.make_album("Second", 2001)
        await self.make_song("One", first_album_id, 1)
        radio_id = await self.make_empty_radio()
        list_filter = {
            "filters": {
                "album_ids": [first_album_id, second_album_id],
            },
            "sort": "track",
        }

        response = await self.add_by_filter(radio_id, list_filter)

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "Sort 'track' needs one album in album_ids"})
        self.assertEqual(await self.read_queue(radio_id), [])

    async def test_a_filter_by_genre_goes_in_by_the_sort_it_says(self) -> None:
        new_album_id = await self.make_album("New", 2010)
        old_album_id = await self.make_album("Old", 1990)
        new_song = await self.make_song("New one", new_album_id, 1)
        old_song = await self.make_song("Old one", old_album_id, 1)
        other_song = await self.make_song("Other", old_album_id, 2)
        async with session_factory() as session:
            genres = await GenreService(session).save([{"name": "Rock"}, {"name": "Jazz"}])
        await save_song_values(new_song, {"genre_ids": [genres[0].id]})
        await save_song_values(old_song, {"genre_ids": [genres[0].id]})
        await save_song_values(other_song, {"genre_ids": [genres[1].id]})
        radio_id = await self.make_empty_radio()
        list_filter = {
            "filters": {
                "genre_ids": [genres[0].id],
            },
            "sort": "year",
        }

        response = await self.add_by_filter(radio_id, list_filter)

        self.assertEqual(response.json(), build_added_answer(2, 2))
        self.assertEqual(await self.read_queue(radio_id), [old_song, new_song])

    async def test_a_sorted_queue_keeps_the_song_that_is_on_first_and_moves_the_played_ones_too(self) -> None:
        alpha = await self.make_song("Alpha", None, None)
        bravo = await self.make_song("Bravo", None, None)
        charlie = await self.make_song("Charlie", None, None)
        delta = await self.make_song("Delta", None, None)
        radio_id = await self.make_radio([charlie, alpha, delta, bravo])
        async with session_factory() as session:
            await RadioService(session).move_marker(radio_id, delta)

        await self.sort_queue(radio_id, "title")
        self.assertEqual(await self.read_queue(radio_id), [delta, alpha, bravo, charlie])
        await self.sort_queue(radio_id, "arrival")
        self.assertEqual(await self.read_queue(radio_id), [delta, charlie, alpha, bravo])

    async def test_a_queue_with_no_song_marked_keeps_its_first_one_first(self) -> None:
        alpha = await self.make_song("Alpha", None, None)
        bravo = await self.make_song("Bravo", None, None)
        charlie = await self.make_song("Charlie", None, None)
        radio_id = await self.make_radio([charlie, bravo, alpha])

        await self.sort_queue(radio_id, "random")
        queue = await self.read_queue(radio_id)

        self.assertEqual(queue[0], charlie)
        self.assertEqual(sorted(queue), sorted([alpha, bravo, charlie]))

    async def test_a_queue_by_album_goes_by_the_year_of_the_albums_and_then_their_tracklists(self) -> None:
        new_album_id = await self.make_album("Alpha", 2010)
        old_album_id = await self.make_album("Zulu", 1990)
        new_first = await self.make_song("New one", new_album_id, 1)
        old_second = await self.make_song("Old two", old_album_id, 2)
        old_first = await self.make_song("Old one", old_album_id, 1)
        loose = await self.make_song("Aardvark", None, None)
        radio_id = await self.make_radio([loose, new_first, old_second, old_first])

        await self.sort_queue(radio_id, "album")

        self.assertEqual(await self.read_queue(radio_id), [loose, old_first, old_second, new_first])

    async def test_an_unknown_order_and_a_radio_of_someone_else_are_refused(self) -> None:
        radio_id = await self.make_radio([await self.make_song("Alpha", None, None)])

        response = await self.post_sort(radio_id, "colour")
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "'colour' is not an order of a queue"})
        await self.log_in("stranger")
        response = await self.post_sort(radio_id, "title")
        self.assertEqual(response.status_code, 404, msg=response.text)
