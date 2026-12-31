from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from typing import Any

from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission
from ov_radio.testing.catalog_samples import build_added_answer, build_ids_filter, create_song
from ov_radio.testing.http_test_case import HttpTestCase


class TestRadioPlaylistCopies(HttpTestCase):
    # A radio filled by the songs of a playlist in its order, and a playlist made from a radio: new, of the user who asks,
    # with the songs the radio has at that moment in its order

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.maker_id = await self.create_user("maker", [Permission.LIBRARY_VIEW, Permission.PLAYLISTS_CREATE])
        self.reader_id = await self.create_user("reader", [Permission.LIBRARY_VIEW, Permission.PLAYLISTS_CREATE])
        self.listener_id = await self.create_user("listener", [Permission.LIBRARY_VIEW])
        self.song_ids = []
        for title in ("Alpha", "Bravo", "Charlie"):
            self.song_ids.append(await create_song(title))

    # region Helpers

    async def make_playlist(self, song_ids: list[int], public: bool = False) -> int:
        await self.log_in("maker")
        songs = []
        for song_id in song_ids:
            entry = {
                "song_id": song_id,
                "source_id": None,
            }
            songs.append(entry)
        item = {
            "name": "Rock",
            "public": public,
            "songs": songs,
        }
        response = await self.client.post("/playlists/save", json=[item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    async def make_radio(self, song_ids: list[int]) -> int:
        radio_id = await self.make_empty_radio()

        # One song at a time, so the queue keeps the order of the ids given
        for song_id in song_ids:
            response = await self.add_by_filter(radio_id, build_ids_filter([song_id]))
            self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

    async def make_empty_radio(self) -> int:
        await self.log_in("maker")
        response = await self.client.post("/radios/save", json=[{"name": "Mix"}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    async def add_by_filter(self, radio_id: int, list_filter: dict[str, Any]) -> Any:
        body = {
            "id": radio_id,
            "filter": list_filter,
        }
        return await self.client.post("/radios/songs/add", json=body)

    def build_playlist_filter(self, playlist_id: int) -> dict[str, Any]:
        return {
            "filters": {
                "playlist_ids": [playlist_id],
            },
            "sort": "playlist",
        }

    async def scroll(self, path: str, row_id: int) -> list[dict[str, Any]]:
        response = await self.client.request("QUERY", path, json={"id": row_id})
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()["items"]

    def read_ids(self, items: list[dict[str, Any]]) -> list[int]:
        ids = []
        for item in items:
            ids.append(item["id"])
        return ids

    # endregion

    async def test_a_playlist_filter_sorted_by_playlist_keeps_its_order_and_puts_the_songs_by_hand(self) -> None:
        alpha, bravo, charlie = self.song_ids
        playlist_id = await self.make_playlist([charlie, alpha, bravo])
        radio_id = await self.make_empty_radio()

        response = await self.add_by_filter(radio_id, self.build_playlist_filter(playlist_id))

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), build_added_answer(3, 3))
        items = await self.scroll("/radios/songs", radio_id)
        self.assertEqual(self.read_ids(items), [charlie, alpha, bravo])
        for item in items:
            self.assertEqual(item["radio_origin"], int(RadioSongOrigin.HAND))

    async def test_a_song_twice_in_the_playlist_goes_in_once_at_its_first_place(self) -> None:
        alpha, bravo, charlie = self.song_ids
        playlist_id = await self.make_playlist([bravo, alpha, bravo, charlie])
        radio_id = await self.make_empty_radio()

        response = await self.add_by_filter(radio_id, self.build_playlist_filter(playlist_id))

        self.assertEqual(response.json(), build_added_answer(3, 3))
        self.assertEqual(self.read_ids(await self.scroll("/radios/songs", radio_id)), [bravo, alpha, charlie])

    async def test_the_queue_does_not_follow_the_playlist(self) -> None:
        alpha, bravo, charlie = self.song_ids
        playlist_id = await self.make_playlist([alpha])
        radio_id = await self.make_empty_radio()
        await self.add_by_filter(radio_id, self.build_playlist_filter(playlist_id))

        response = await self.client.post("/playlists/songs/add", json={"id": playlist_id, "song_ids": [bravo]})
        self.assertEqual(response.status_code, 200, msg=response.text)

        self.assertEqual(self.read_ids(await self.scroll("/radios/songs", radio_id)), [alpha])

    async def test_an_empty_playlist_adds_nothing(self) -> None:
        playlist_id = await self.make_playlist([])
        radio_id = await self.make_empty_radio()

        response = await self.add_by_filter(radio_id, self.build_playlist_filter(playlist_id))

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), build_added_answer(0, 0))

    async def test_the_playlist_sort_needs_one_playlist_in_the_filter(self) -> None:
        radio_id = await self.make_empty_radio()
        list_filter = build_ids_filter(self.song_ids)
        list_filter["sort"] = "playlist"

        response = await self.add_by_filter(radio_id, list_filter)

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "Sort 'playlist' needs one playlist in playlist_ids"})
        self.assertEqual(await self.scroll("/radios/songs", radio_id), [])

    async def test_a_playlist_from_a_radio_has_its_queue_in_order_private_and_without_sources(self) -> None:
        alpha, bravo, charlie = self.song_ids
        radio_id = await self.make_radio([bravo, charlie, alpha])

        response = await self.client.post("/playlists/from-radio", json={"id": radio_id, "name": "Saved mix"})

        self.assertEqual(response.status_code, 200, msg=response.text)
        row = response.json()
        self.assertEqual(row["name"], "Saved mix")
        self.assertFalse(row["public"])
        self.assertEqual(row["sources"], [])
        self.assertEqual(row["playlist_users"][0]["user_id"], self.maker_id)
        self.assertTrue(row["can_edit"])
        self.assertEqual(self.read_ids(await self.scroll("/playlists/songs", row["id"])), [bravo, charlie, alpha])

    async def test_a_playlist_from_a_radio_needs_playlists_create_and_to_see_the_radio(self) -> None:
        radio_id = await self.make_radio([self.song_ids[0]])

        await self.log_in("reader")
        response = await self.client.post("/playlists/from-radio", json={"id": radio_id, "name": "Taken"})
        self.assertEqual(response.status_code, 404, msg=response.text)
        await self.log_in("listener")
        response = await self.client.post("/playlists/from-radio", json={"id": radio_id, "name": "Taken"})
        self.assertEqual(response.status_code, 403, msg=response.text)
