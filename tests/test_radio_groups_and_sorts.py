from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from typing import Any

from ov_radio.database.sessions import session_factory
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase


class TestRadioGroupsAndSorts(HttpTestCase):
    # A radio made from an artist, an album or a genre, with its songs in the order of their albums; and a queue put in
    # another order, the song that is on first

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

    async def make_radio(self, song_ids: list[int]) -> int:
        await self.log_in("maker")
        response = await self.client.post("/radios/save", json=[{"name": "Mix"}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        radio_id = response.json()[0]["id"]
        body = {
            "id": radio_id,
            "song_ids": song_ids,
        }
        response = await self.client.post("/radios/songs/add", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

    async def post_from_group(self, kind: str, group_id: int) -> Any:
        await self.log_in("maker")
        body = {
            "kind": kind,
            "id": group_id,
            "name": "Group radio",
        }
        return await self.client.post("/radios/from-group", json=body)

    async def make_from_group(self, kind: str, group_id: int) -> dict[str, Any]:
        response = await self.post_from_group(kind, group_id)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()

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

    async def test_a_radio_from_an_album_has_its_tracklist_put_by_hand(self) -> None:
        album_id = await self.make_album("First", 2000)
        third = await self.make_song("Third", album_id, 3)
        first = await self.make_song("First", album_id, 1)
        second = await self.make_song("Second", album_id, 2)

        row = await self.make_from_group("albums", album_id)

        self.assertEqual(row["name"], "Group radio")
        self.assertEqual(row["radio_users"][0]["user_id"], self.maker_id)
        items = await self.read_queue_items(row["id"])
        ids = []
        for item in items:
            ids.append(item["id"])
            self.assertEqual(item["radio_origin"], int(RadioSongOrigin.HAND))
        self.assertEqual(ids, [first, second, third])

    async def test_a_radio_from_an_artist_goes_album_by_album_from_the_oldest(self) -> None:
        new_album_id = await self.make_album("New", 2010)
        old_album_id = await self.make_album("Old", 1990)
        loose = await self.make_song("Loose", None, None)
        new_second = await self.make_song("New two", new_album_id, 2)
        new_first = await self.make_song("New one", new_album_id, 1)
        old_first = await self.make_song("Old one", old_album_id, 1)

        row = await self.make_from_group("artists", self.artist_id)

        self.assertEqual(await self.read_queue(row["id"]), [old_first, new_first, new_second, loose])

    async def test_a_radio_from_a_genre_goes_album_by_album_from_the_oldest(self) -> None:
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

        row = await self.make_from_group("genres", genres[0].id)

        self.assertEqual(await self.read_queue(row["id"]), [old_song, new_song])

    async def test_a_radio_from_a_group_that_does_not_exist_is_refused(self) -> None:
        response = await self.post_from_group("albums", 999999)
        self.assertEqual(response.status_code, 404, msg=response.text)

        response = await self.post_from_group("playlists", 1)
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "'playlists' is not a kind of group"})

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

    async def test_a_queue_by_album_follows_the_tracklists(self) -> None:
        album_id = await self.make_album("Only", 2000)
        second = await self.make_song("Second", album_id, 2)
        first = await self.make_song("First", album_id, 1)
        loose = await self.make_song("Aardvark", None, None)
        radio_id = await self.make_radio([loose, second, first])

        await self.sort_queue(radio_id, "album")

        self.assertEqual(await self.read_queue(radio_id), [loose, first, second])

    async def test_an_unknown_order_and_a_radio_of_someone_else_are_refused(self) -> None:
        radio_id = await self.make_radio([await self.make_song("Alpha", None, None)])

        response = await self.post_sort(radio_id, "colour")
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "'colour' is not an order of a queue"})
        await self.log_in("stranger")
        response = await self.post_sort(radio_id, "title")
        self.assertEqual(response.status_code, 404, msg=response.text)
