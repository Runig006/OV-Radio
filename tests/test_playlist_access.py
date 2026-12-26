from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from typing import Any

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.models.playlist import Playlist
from ov_radio.models.user import Permission, User
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.testing.catalog_samples import create_song
from ov_radio.testing.http_test_case import HttpTestCase

# A source as the sync leaves it, saved straight into the row: no module checks it here
SOURCE = {
    "id": "source",
    "type": "test",
    "ref": {"query": "rock"},
    "options": {},
    "sync_deletes": False,
    "sync_interval_hours": None,
    "synced_at": None,
    "attempted_at": None,
    "last_error": None,
}


class TestPlaylistAccess(HttpTestCase):
    # Who sees a playlist and who changes it: its editors change it, the users it is shared with read it, a public one
    # is read by everybody and the rest do not see it

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.maker_id = await self.create_user("maker", [Permission.LIBRARY_VIEW, Permission.PLAYLISTS_CREATE,
                                                         Permission.LIBRARY_ADD])
        self.friend_id = await self.create_user("friend", [Permission.LIBRARY_VIEW])
        self.stranger_id = await self.create_user("stranger", [Permission.LIBRARY_VIEW])
        self.admin_id = await self.create_user("admin", [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE])
        self.song_id = await create_song("Golpe maestro")

    # region Helpers

    async def save(self, items: list[dict[str, Any]]) -> httpx.Response:
        return await self.client.post("/playlists/save", json=items)

    async def make_playlist(self, friend_edits: bool | None, public: bool = False) -> int:
        # Made by the maker; shared with the friend to edit or to read, or not shared when None
        await self.log_in("maker")
        item = {"name": "Rock", "public": public}
        if friend_edits is not None:
            item["users"] = [{"user_id": self.friend_id, "can_edit": friend_edits}]
        response = await self.save([item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    async def list_ids(self) -> dict[int, bool]:
        # The playlists the user logged in sees, and whether it may edit each
        response = await self.client.request("QUERY", "/playlists/list", json={})
        self.assertEqual(response.status_code, 200, msg=response.text)
        found = {}
        for row in response.json()["items"]:
            found[row["id"]] = row["can_edit"]
        return found

    async def answers_of(self, playlist_id: int) -> dict[str, int]:
        # The status of each way to read or change the playlist, for the user logged in
        answers = {}
        songs = {"id": playlist_id, "song_ids": [self.song_id]}
        calls = {
            "find": ("QUERY", "/playlists/find", {"ids": [playlist_id]}),
            "songs": ("QUERY", "/playlists/songs", {"id": playlist_id}),
            "save": ("POST", "/playlists/save", [{"id": playlist_id, "name": "Renamed"}]),
            "add": ("POST", "/playlists/songs/add", songs),
            "remove": ("DELETE", "/playlists/songs/remove", songs),
            "delete": ("DELETE", "/playlists/delete", {"ids": [playlist_id]}),
        }
        for name, (method, path, body) in calls.items():
            answers[name] = (await self.client.request(method, path, json=body)).status_code
        return answers

    # endregion

    async def test_the_maker_is_its_editor_whatever_the_body_says(self) -> None:
        await self.log_in("maker")
        item = {
            "name": "Rock",
            "public": False,
            "users": [{"user_id": self.maker_id, "can_edit": False}, {"user_id": self.friend_id, "can_edit": False}],
        }
        response = await self.save([item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        row = response.json()[0]
        self.assertTrue(row["can_edit"])
        users = []
        for playlist_user in row["playlist_users"]:
            users.append((playlist_user["user_id"], playlist_user["can_edit"], playlist_user["user_name"]))
        self.assertEqual(users, [(self.maker_id, True, "maker"), (self.friend_id, False, "friend")])

        response = await self.save([{"name": "Theirs", "public": False, "user_id": self.friend_id}])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "'user_id' cannot be saved in playlists"})

    async def test_an_editor_changes_it_and_a_reader_and_a_stranger_do_not(self) -> None:
        edited_id = await self.make_playlist(True)
        read_id = await self.make_playlist(False)
        hidden_id = await self.make_playlist(None)

        await self.log_in("friend")
        self.assertEqual(await self.list_ids(), {edited_id: True, read_id: False})
        editor = {"find": 200, "songs": 200, "save": 200, "add": 200, "remove": 200, "delete": 204}
        reader = {"find": 200, "songs": 200, "save": 403, "add": 403, "remove": 403, "delete": 403}
        stranger = {"find": 404, "songs": 404, "save": 404, "add": 404, "remove": 404, "delete": 404}
        self.assertEqual(await self.answers_of(edited_id), editor)
        self.assertEqual(await self.answers_of(read_id), reader)
        self.assertEqual(await self.answers_of(hidden_id), stranger)

    async def test_a_public_one_is_read_by_everybody_and_changed_by_its_editors(self) -> None:
        playlist_id = await self.make_playlist(None, public=True)
        await self.log_in("stranger")
        self.assertEqual(await self.list_ids(), {playlist_id: False})
        reader = {"find": 200, "songs": 200, "save": 403, "add": 403, "remove": 403, "delete": 403}
        self.assertEqual(await self.answers_of(playlist_id), reader)

    async def test_without_playlists_create_a_new_one_is_refused(self) -> None:
        await self.log_in("friend")
        response = await self.save([{"name": "Mine", "public": False}])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Missing permission playlists.create"})

    async def test_a_playlist_keeps_one_editor_and_its_users_exist(self) -> None:
        playlist_id = await self.make_playlist(False)
        readers = [{"user_id": self.friend_id, "can_edit": False}]
        twice = [{"user_id": self.maker_id, "can_edit": True}, {"user_id": self.maker_id, "can_edit": False}]
        unknown = [{"user_id": self.maker_id, "can_edit": True}, {"user_id": 999999}]
        response = await self.save([{"id": playlist_id, "users": readers}])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "A Playlist needs one editor at least"})
        self.assertEqual((await self.save([{"id": playlist_id, "users": twice}])).status_code, 422)
        self.assertEqual((await self.save([{"id": playlist_id, "users": unknown}])).status_code, 404)

        # Handed over: the maker leaves it, and a private one it is not in is not there for it
        response = await self.save([{"id": playlist_id, "users": [{"user_id": self.friend_id, "can_edit": True}]}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(await self.list_ids(), {})
        await self.log_in("friend")
        self.assertEqual(await self.list_ids(), {playlist_id: True})

    async def test_the_sources_need_library_add(self) -> None:
        playlist_id = await self.make_playlist(True)
        async with session_factory() as session:
            playlist = await session.get(Playlist, playlist_id)
            playlist.sources = [dict(SOURCE)]
            await session.commit()

        # The friend edits it but brings no songs: the sources it gets back as they are pass, any change does not
        await self.log_in("friend")
        kept = {}
        for key, value in SOURCE.items():
            if key not in ("synced_at", "attempted_at", "last_error"):
                kept[key] = value
        response = await self.save([{"id": playlist_id, "name": "Renamed", "sources": [kept]}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        response = await self.save([{"id": playlist_id, "sources": []}])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Missing permission library.add"})
        changed = {**kept, "sync_interval_hours": 1}
        self.assertEqual((await self.save([{"id": playlist_id, "sources": [changed]}])).status_code, 403)
        response = await self.client.post("/playlists/sync", json={"id": playlist_id})
        self.assertEqual(response.status_code, 403)

    async def test_anyone_who_sees_the_library_finds_users_by_name_and_nothing_else(self) -> None:
        await self.log_in("friend")
        response = await self.client.request("QUERY", "/users/names", json={"search": "MAK"})
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), [{"id": self.maker_id, "name": "maker"}])
        response = await self.client.request("QUERY", "/users/names", json={})
        self.assertEqual(len(response.json()), 4)
        self.assertEqual((await self.client.request("QUERY", "/users/list", json={})).status_code, 403)

    async def delete_users(self, user_ids: list[int]) -> httpx.Response:
        await self.log_in("admin")
        return await self.client.request("DELETE", "/users/delete", json={"ids": user_ids})

    async def shares_of(self, playlist_id: int) -> dict[int, bool]:
        # Who the playlist is shared with and whether each edits it, read straight from the database
        async with session_factory() as session:
            rows = await PlaylistRepository(session).find_detailed_models_by_ids([playlist_id])
            shares = {}
            for playlist_user in rows[0].playlist_users:
                shares[playlist_user.user_id] = playlist_user.can_edit
            return shares

    async def test_a_reader_leaves_its_playlists(self) -> None:
        playlist_id = await self.make_playlist(False)
        response = await self.delete_users([self.friend_id])
        self.assertEqual(response.status_code, 204, msg=response.text)
        self.assertEqual(await self.shares_of(playlist_id), {self.maker_id: True})

    async def test_an_editor_with_another_editor_leaves_it_to_that_one(self) -> None:
        playlist_id = await self.make_playlist(True)
        response = await self.delete_users([self.maker_id])
        self.assertEqual(response.status_code, 204, msg=response.text)
        self.assertEqual(await self.shares_of(playlist_id), {self.friend_id: True})

    async def test_the_only_reader_takes_the_playlist_of_its_last_editor(self) -> None:
        playlist_id = await self.make_playlist(False)
        response = await self.delete_users([self.maker_id])
        self.assertEqual(response.status_code, 204, msg=response.text)
        self.assertEqual(await self.shares_of(playlist_id), {self.friend_id: True})

    async def test_the_last_editor_stays_with_nobody_to_take_the_playlist(self) -> None:
        # Nobody else; only a reader that goes too; two readers to choose from; public, read by everybody
        alone_id = await self.make_playlist(None)
        public_id = await self.make_playlist(None, public=True)
        reader_id = await self.make_playlist(False)
        item = {
            "name": "Two readers",
            "users": [{"user_id": self.friend_id, "can_edit": False}, {"user_id": self.stranger_id, "can_edit": False}],
        }
        two_readers_id = (await self.save([item])).json()[0]["id"]

        response = await self.delete_users([self.maker_id])
        self.assertEqual(response.status_code, 422)
        blocked_ids = [alone_id, public_id, two_readers_id]
        self.assertIn(f"playlists {blocked_ids} would have no editor", response.json()["detail"])
        response = await self.delete_users([self.maker_id, self.friend_id])
        self.assertEqual(response.status_code, 422)
        blocked_ids = [alone_id, public_id, reader_id]
        self.assertIn(f"playlists {blocked_ids} would have no editor", response.json()["detail"])

        # Nothing changed: the users are there and the reader still only reads
        async with session_factory() as session:
            self.assertIsNotNone(await session.get(User, self.maker_id))
            self.assertIsNotNone(await session.get(User, self.friend_id))
        self.assertEqual(await self.shares_of(reader_id), {self.maker_id: True, self.friend_id: False})

    async def test_every_editor_at_once_is_refused_like_one(self) -> None:
        playlist_id = await self.make_playlist(True)
        response = await self.delete_users([self.maker_id, self.friend_id])
        self.assertEqual(response.status_code, 422)
        self.assertIn(f"playlists [{playlist_id}] would have no editor", response.json()["detail"])
        self.assertEqual(await self.shares_of(playlist_id), {self.maker_id: True, self.friend_id: True})


if __name__ == "__main__":
    unittest.main()
