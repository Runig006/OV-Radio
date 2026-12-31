from ov_radio.testing.test_environment import TEMP_DIR

import logging
import uuid
from typing import Any

import httpx
from fastapi.routing import APIRoute

from ov_radio.controllers.http import find_http_controllers
from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.main import app
from ov_radio.models.user import Permission
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.logs.party_token_mask import PartyTokenMask, mask_party_token
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase

# The local storage of the test environment
STORAGE_DIR = TEMP_DIR / "storage"

# What a guest gets of each song, and nothing else
GUEST_SONG_FIELDS = ["album", "artists", "duration", "has_cover", "id", "is_playable", "replaygain_track_gain",
                     "title", "variant"]

# The routes of the API that need no session: the login, and the ones of a party, which have their own tests
OPEN_PATHS = ("/auth/login", "/party/")

AUDIO_BYTES = bytes(range(256)) * 8
COVER_BYTES = b"RIFF fake webp"


class TestRadioModes(HttpTestCase):
    # A radio is shared as a playlist is, and has the party as one mode more: open to anybody with the link, without login

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.maker_id = await self.create_user("maker", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        self.friend_id = await self.create_user("friend", [Permission.LIBRARY_VIEW])
        self.stranger_id = await self.create_user("stranger", [Permission.LIBRARY_VIEW])
        self.guest = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api")
        self.addAsyncCleanup(self.guest.aclose)

        # A song with a file and a cover, one without file, and one that is not in the queue
        artist_id = await create_artist("Ada")
        album_id = await create_album("Analytical", artist_id, [])
        self.playable_id = await create_song("Playable", artist_id, album_id)
        self.silent_id = await create_song("Silent")
        self.outside_id = await create_song("Outside")
        key = f"party-{uuid.uuid4().hex}"
        (STORAGE_DIR / key).parent.mkdir(parents=True, exist_ok=True)
        (STORAGE_DIR / (key + ".opus")).write_bytes(AUDIO_BYTES)
        (STORAGE_DIR / (key + ".webp")).write_bytes(COVER_BYTES)
        values = {
            "file": "local://" + key + ".opus",
            "size": len(AUDIO_BYTES),
            "cover": "local://" + key + ".webp",
        }
        await save_song_values(self.playable_id, values)

    # region Helpers

    async def make_radio(self, friend_edits: bool | None = None, name: str = "Mix") -> int:
        # Made by the maker; shared with the friend to edit or to read, or not shared when None
        await self.log_in("maker")
        item: dict[str, Any] = {"name": name}
        if friend_edits is not None:
            item["users"] = [self.build_user(self.friend_id, friend_edits)]
        response = await self.client.post("/radios/save", json=[item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    def build_user(self, user_id: int, can_edit: bool) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "can_edit": can_edit,
        }

    async def fill_radio(self, radio_id: int) -> None:
        await self.log_in("maker")
        body = {
            "id": radio_id,
            "filter": {
                "filters": {
                    "ids": [self.playable_id, self.silent_id],
                },
            },
        }
        response = await self.client.post("/radios/songs/add", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)

    async def set_mode(self, radio_id: int, mode: str) -> httpx.Response:
        body = {
            "id": radio_id,
            "mode": mode,
        }
        return await self.client.post("/radios/mode", json=body)

    async def make_party(self) -> tuple[int, str]:
        radio_id = await self.make_radio()
        await self.fill_radio(radio_id)
        response = await self.set_mode(radio_id, "party")
        self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id, response.json()["party_token"]

    async def find_radio(self, radio_id: int) -> httpx.Response:
        return await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})

    async def list_ids(self) -> list[int]:
        response = await self.client.request("QUERY", "/radios/list", json={})
        self.assertEqual(response.status_code, 200, msg=response.text)
        ids = []
        for row in response.json()["items"]:
            ids.append(row["id"])
        return ids

    async def read_party_songs(self, token: str) -> httpx.Response:
        return await self.guest.request("QUERY", f"/party/{token}/songs", json={})

    # endregion

    async def test_a_radio_is_private_at_first_and_its_party_token_is_not_in_the_save_fields(self) -> None:
        radio_id = await self.make_radio()
        row = (await self.find_radio(radio_id)).json()[0]
        self.assertEqual(row["mode"], "private")
        self.assertFalse(row["public"])
        self.assertIsNone(row["party_token"])

        for field, value in (("public", True), ("party_token", "mine")):
            item = {
                "id": radio_id,
                field: value,
            }
            response = await self.client.post("/radios/save", json=[item])
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json(), {"detail": f"'{field}' cannot be saved in radios"})

    async def test_each_mode_is_seen_by_an_editor_a_reader_another_user_and_nobody(self) -> None:
        radio_id = await self.make_radio(False)
        await self.log_in("maker")
        expected_by_mode = {
            "private": (200, "private", False),
            "public": (200, "public", False),
            "party": (200, "party", True),
        }
        for mode, (editor_status, editor_mode, has_token) in expected_by_mode.items():
            response = await self.set_mode(radio_id, mode)
            self.assertEqual(response.status_code, editor_status, msg=response.text)
            token = response.json()["party_token"]
            self.assertEqual(response.json()["mode"], editor_mode)
            self.assertEqual(token is not None, has_token)

            # A reader sees the mode but never the token
            await self.log_in("friend")
            row = (await self.find_radio(radio_id)).json()[0]
            self.assertEqual(row["mode"], mode)
            self.assertNotIn("party_token", row)
            self.assertFalse(row["can_edit"])
            self.assertIn(radio_id, await self.list_ids())

            # Another user sees a private radio as one that does not exist, and the others without token
            await self.log_in("stranger")
            if mode == "private":
                self.assertEqual((await self.find_radio(radio_id)).status_code, 404)
                self.assertNotIn(radio_id, await self.list_ids())
            else:
                row = (await self.find_radio(radio_id)).json()[0]
                self.assertEqual(row["mode"], mode)
                self.assertNotIn("party_token", row)
                self.assertIn(radio_id, await self.list_ids())

            # Nobody has no radios at all
            self.guest.cookies.clear()
            response = await self.guest.request("QUERY", "/radios/find", json={"ids": [radio_id]})
            self.assertEqual(response.status_code, 401)
            await self.log_in("maker")

    async def test_a_private_radio_is_a_404_for_the_others_in_every_route(self) -> None:
        radio_id = await self.make_radio()
        await self.log_in("stranger")
        mode = {
            "id": radio_id,
            "mode": "public",
        }
        calls = {
            "find": ("QUERY", "/radios/find", {"ids": [radio_id]}),
            "songs": ("QUERY", "/radios/songs", {"id": radio_id}),
            "mode": ("POST", "/radios/mode", mode),
            "renew": ("POST", "/radios/party/renew", {"id": radio_id}),
            "delete": ("DELETE", "/radios/delete", {"ids": [radio_id]}),
        }
        for name, (method, path, body) in calls.items():
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, 404, msg=name + " " + response.text)
            self.assertEqual(response.json(), {"detail": f"Radios [{radio_id}] do not exist"}, msg=name)

    async def test_only_an_editor_changes_the_mode_and_the_users_of_a_radio(self) -> None:
        radio_id = await self.make_radio(False)
        await self.set_mode(radio_id, "public")

        await self.log_in("friend")
        self.assertEqual((await self.set_mode(radio_id, "party")).status_code, 403)
        await self.log_in("stranger")
        self.assertEqual((await self.set_mode(radio_id, "private")).status_code, 403)
        response = await self.client.post("/radios/party/renew", json={"id": radio_id})
        self.assertEqual(response.status_code, 403)

        await self.log_in("maker")
        item = {
            "id": radio_id,
            "users": [self.build_user(self.friend_id, False)],
        }
        response = await self.client.post("/radios/save", json=[item])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "A Radio needs one editor at least"})
        item["users"] = [self.build_user(self.friend_id, True), self.build_user(self.maker_id, True)]
        response = await self.client.post("/radios/save", json=[item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.log_in("friend")
        self.assertEqual((await self.set_mode(radio_id, "party")).status_code, 200)

    async def test_a_wrong_mode_is_a_422(self) -> None:
        radio_id = await self.make_radio()
        self.assertEqual((await self.set_mode(radio_id, "loud")).status_code, 422)

    async def test_the_party_keeps_its_token_when_asked_again_and_dies_when_left_or_renewed(self) -> None:
        radio_id, token = await self.make_party()
        self.assertEqual(len(token), 43)
        self.assertEqual((await self.guest.get(f"/party/{token}")).status_code, 200)

        again = await self.set_mode(radio_id, "party")
        self.assertEqual(again.json()["party_token"], token)
        self.assertEqual((await self.guest.get(f"/party/{token}")).status_code, 200)

        renewed = await self.client.post("/radios/party/renew", json={"id": radio_id})
        self.assertEqual(renewed.status_code, 200, msg=renewed.text)
        new_token = renewed.json()["party_token"]
        self.assertNotEqual(new_token, token)
        self.assertEqual((await self.guest.get(f"/party/{token}")).status_code, 404)
        self.assertEqual((await self.guest.get(f"/party/{new_token}")).status_code, 200)

        public = await self.set_mode(radio_id, "public")
        self.assertIsNone(public.json()["party_token"])
        self.assertTrue(public.json()["public"])
        self.assertEqual((await self.guest.get(f"/party/{new_token}")).status_code, 404)
        self.assertEqual((await self.read_party_songs(new_token)).status_code, 404)

        # A new party is a new link
        back = await self.set_mode(radio_id, "party")
        self.assertNotIn(back.json()["party_token"], (token, new_token))

        private = await self.set_mode(radio_id, "private")
        self.assertFalse(private.json()["public"])
        self.assertIsNone(private.json()["party_token"])

    async def test_only_a_party_has_a_link_to_renew(self) -> None:
        radio_id = await self.make_radio()
        response = await self.client.post("/radios/party/renew", json={"id": radio_id})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": f"Radio {radio_id} is not a party"})

    async def test_a_guest_reads_the_name_and_the_queue_with_only_the_listed_fields(self) -> None:
        radio_id, token = await self.make_party()

        response = await self.guest.get(f"/party/{token}")
        self.assertEqual(response.status_code, 200, msg=response.text)
        expected = {
            "name": "Mix",
            "song_count": 2,
        }
        self.assertEqual(response.json(), expected)
        self.assertEqual(response.headers["cache-control"], "private, no-store")

        response = await self.read_party_songs(token)
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        body = response.json()
        self.assertEqual(sorted(body.keys()), ["items", "next_cursor", "total"])
        self.assertEqual(body["total"], 2)
        first, second = body["items"]
        self.assertEqual(sorted(first.keys()), GUEST_SONG_FIELDS)
        self.assertEqual(sorted(second.keys()), GUEST_SONG_FIELDS)
        self.assertEqual(first["title"], "Playable")
        self.assertEqual(first["artists"], ["Ada"])
        self.assertEqual(first["album"], "Analytical")
        self.assertTrue(first["has_cover"])
        self.assertTrue(first["is_playable"])
        self.assertEqual(second["title"], "Silent")
        self.assertEqual(second["artists"], [])
        self.assertIsNone(second["album"])
        self.assertFalse(second["has_cover"])
        self.assertFalse(second["is_playable"])

        # The queue is read by cursor
        page = await self.guest.request("QUERY", f"/party/{token}/songs", json={"limit": 1})
        self.assertEqual([item["title"] for item in page.json()["items"]], ["Playable"])
        next_body = {
            "limit": 1,
            "cursor": page.json()["next_cursor"],
        }
        rest = await self.guest.request("QUERY", f"/party/{token}/songs", json=next_body)
        self.assertEqual([item["title"] for item in rest.json()["items"]], ["Silent"])
        self.assertIsNone(rest.json()["next_cursor"])

    async def test_a_guest_gets_the_file_with_ranges_and_the_cover_never_public(self) -> None:
        radio_id, token = await self.make_party()

        response = await self.guest.get(f"/party/{token}/songs/{self.playable_id}/file")
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.content, AUDIO_BYTES)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertNotIn("public", response.headers["cache-control"])

        response = await self.guest.get(f"/party/{token}/songs/{self.playable_id}/file", headers={"Range": "bytes=10-19"})
        self.assertEqual(response.status_code, 206, msg=response.text)
        self.assertEqual(response.headers["content-range"], f"bytes 10-19/{len(AUDIO_BYTES)}")
        self.assertEqual(response.content, AUDIO_BYTES[10:20])
        self.assertNotIn("public", response.headers["cache-control"])

        response = await self.guest.get(f"/party/{token}/songs/{self.playable_id}/cover")
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.content, COVER_BYTES)
        self.assertEqual(response.headers["content-type"], "image/webp")
        self.assertEqual(response.headers["cache-control"], "private, max-age=31536000, immutable")

        # A song of the queue without file or cover has nothing to give
        self.assertEqual((await self.guest.get(f"/party/{token}/songs/{self.silent_id}/file")).status_code, 404)
        self.assertEqual((await self.guest.get(f"/party/{token}/songs/{self.silent_id}/cover")).status_code, 404)

    async def test_a_song_out_of_the_queue_or_in_the_trash_and_a_dead_link_are_the_same_404(self) -> None:
        radio_id, token = await self.make_party()
        async with session_factory() as session:
            await SongService(session).delete([self.silent_id], trash=True)

        answers = []
        for song_id in (self.outside_id, self.silent_id, 999999):
            for route in ("file", "cover"):
                response = await self.guest.get(f"/party/{token}/songs/{song_id}/{route}")
                answers.append((response.status_code, response.json()))
        for route in ("", "/songs/1/file", "/songs/1/cover"):
            response = await self.guest.get(f"/party/not-a-token{route}")
            answers.append((response.status_code, response.json()))
        response = await self.guest.request("QUERY", "/party/not-a-token/songs", json={})
        answers.append((response.status_code, response.json()))
        self.assertEqual(set(map(str, answers)), {str((404, {"detail": "Not found"}))})

        # The song of the trash is not in the queue the guest reads either
        body = (await self.read_party_songs(token)).json()
        self.assertEqual([item["title"] for item in body["items"]], ["Playable"])

    async def test_a_cover_whose_file_is_gone_does_not_tell_the_guest_its_path(self) -> None:
        radio_id, token = await self.make_party()
        await save_song_values(self.playable_id, {"cover": "local://party-gone.webp"})

        response = await self.guest.get(f"/party/{token}/songs/{self.playable_id}/cover")

        self.assertEqual((response.status_code, response.json()), (404, {"detail": "Not found"}))

    async def test_a_radio_that_is_public_only_has_no_party(self) -> None:
        radio_id = await self.make_radio()
        await self.set_mode(radio_id, "public")
        self.assertEqual((await self.guest.get("/party/public")).status_code, 404)

    async def test_a_guest_changes_nothing(self) -> None:
        radio_id, token = await self.make_party()
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            for path in (f"/party/{token}", f"/party/{token}/songs", f"/party/{token}/songs/{self.playable_id}/file"):
                response = await self.guest.request(method, path, json={})
                self.assertEqual(response.status_code, 405, msg=method + " " + path)

    async def test_every_other_route_of_the_api_still_needs_a_session(self) -> None:
        radio_id, token = await self.make_party()
        self.guest.cookies.clear()
        checked = 0
        for controller_class in find_http_controllers():
            for route in controller_class().build_router().routes:
                if not isinstance(route, APIRoute) or route.path.startswith(OPEN_PATHS):
                    continue
                path = route.path
                for name in route.param_convertors:
                    path = path.replace("{" + name + "}", "1")
                for method in route.methods:
                    response = await self.guest.request(method, path, json={})
                    self.assertEqual(response.status_code, 401, msg=f"{method} {route.path} {response.text}")
                    checked += 1
        self.assertGreater(checked, 50)

    async def test_the_users_that_leave_hand_their_radios_to_the_only_reader_or_stay(self) -> None:
        # Shared with one reader: the reader edits it when the only editor is deleted
        handed_id = await self.make_radio(False, "Handed")
        # Shared with nobody, and with two readers: nobody would edit them
        alone_id = await self.make_radio(None, "Alone")
        await self.log_in("maker")
        crowded = {
            "name": "Crowded",
            "users": [self.build_user(self.friend_id, False), self.build_user(self.stranger_id, False)],
        }
        crowded_id = (await self.client.post("/radios/save", json=[crowded])).json()[0]["id"]

        async with session_factory() as session:
            with self.assertRaises(InvalidInputError) as raised:
                await UserService(session).delete([self.maker_id])
        self.assertEqual(str(raised.exception), f"The radios [{alone_id}, {crowded_id}] would have no editor: give them another first")

        async with session_factory() as session:
            await RadioService(session).delete([alone_id, crowded_id])
        async with session_factory() as session:
            await UserService(session).delete([self.maker_id])
        await self.log_in("friend")
        row = (await self.find_radio(handed_id)).json()[0]
        self.assertTrue(row["can_edit"])
        self.assertEqual([user["user_id"] for user in row["radio_users"]], [self.friend_id])

    async def test_the_token_of_a_party_is_masked_in_the_logs(self) -> None:
        radio_id, token = await self.make_party()
        self.assertEqual(mask_party_token(f"/api/party/{token}/songs?x=1"), "/api/party/***/songs?x=1")
        self.assertEqual(mask_party_token(f"/api/party/{token}"), "/api/party/***")
        self.assertEqual(mask_party_token("/api/radios/list"), "/api/radios/list")

        # The access log of uvicorn carries the path as an argument of the record
        record = logging.LogRecord("uvicorn.access", logging.INFO, "x", 1, '%s - "%s %s HTTP/%s" %d',
                                   ("127.0.0.1:1", "GET", f"/api/party/{token}/songs/1/file", "1.1", 200), None)
        self.assertTrue(logging.getLogger("uvicorn.access").filter(record))
        self.assertNotIn(token, record.getMessage())
        self.assertIn("/api/party/***/songs/1/file", record.getMessage())
        filters = []
        for logger_filter in logging.getLogger("uvicorn.access").filters:
            if isinstance(logger_filter, PartyTokenMask):
                filters.append(logger_filter)
        self.assertEqual(len(filters), 1)
