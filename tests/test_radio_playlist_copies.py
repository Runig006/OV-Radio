from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from typing import Any

from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission
from ov_radio.testing.catalog_samples import create_song
from ov_radio.testing.http_test_case import HttpTestCase


class TestRadioPlaylistCopies(HttpTestCase):
    # A radio made from a playlist, and a playlist made from a radio: new, of the user who asks, with the songs the
    # other one has at that moment in its order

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
        await self.log_in("maker")
        response = await self.client.post("/radios/save", json=[{"name": "Mix"}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        radio_id = response.json()[0]["id"]
        if song_ids:
            body = {
                "id": radio_id,
                "song_ids": song_ids,
            }
            response = await self.client.post("/radios/songs/add", json=body)
            self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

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

    async def test_a_radio_from_a_playlist_has_its_songs_in_order_put_by_hand(self) -> None:
        alpha, bravo, charlie = self.song_ids
        playlist_id = await self.make_playlist([charlie, alpha, bravo])

        response = await self.client.post("/radios/from-playlist", json={"id": playlist_id, "name": "Rock radio"})

        self.assertEqual(response.status_code, 200, msg=response.text)
        row = response.json()
        self.assertEqual(row["name"], "Rock radio")
        self.assertEqual(row["song_count"], 3)
        self.assertEqual(row["radio_users"][0]["user_id"], self.maker_id)
        self.assertTrue(row["can_edit"])
        items = await self.scroll("/radios/songs", row["id"])
        self.assertEqual(self.read_ids(items), [charlie, alpha, bravo])
        for item in items:
            self.assertEqual(item["radio_origin"], int(RadioSongOrigin.HAND))

    async def test_the_copy_does_not_follow_the_playlist(self) -> None:
        alpha, bravo, charlie = self.song_ids
        playlist_id = await self.make_playlist([alpha])
        response = await self.client.post("/radios/from-playlist", json={"id": playlist_id, "name": "Copy"})
        radio_id = response.json()["id"]

        response = await self.client.post("/playlists/songs/add", json={"id": playlist_id, "song_ids": [bravo]})
        self.assertEqual(response.status_code, 200, msg=response.text)

        self.assertEqual(self.read_ids(await self.scroll("/radios/songs", radio_id)), [alpha])

    async def test_a_radio_from_an_empty_playlist_is_empty(self) -> None:
        playlist_id = await self.make_playlist([])

        response = await self.client.post("/radios/from-playlist", json={"id": playlist_id, "name": "Empty"})

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()["song_count"], 0)

    async def test_whoever_sees_the_playlist_makes_a_radio_of_their_own_and_nobody_else_does(self) -> None:
        public_id = await self.make_playlist([self.song_ids[0]], True)
        hidden_id = await self.make_playlist([self.song_ids[0]])
        await self.log_in("listener")

        response = await self.client.post("/radios/from-playlist", json={"id": public_id, "name": "Mine"})
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()["radio_users"][0]["user_id"], self.listener_id)
        response = await self.client.post("/radios/from-playlist", json={"id": hidden_id, "name": "Mine"})
        self.assertEqual(response.status_code, 404, msg=response.text)

    async def test_a_radio_from_a_playlist_needs_a_name(self) -> None:
        playlist_id = await self.make_playlist([self.song_ids[0]])

        response = await self.client.post("/radios/from-playlist", json={"id": playlist_id, "name": " "})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "A new Radio needs a name"})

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
