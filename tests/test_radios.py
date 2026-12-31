from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from datetime import datetime
from typing import Any
from unittest.mock import patch


import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.playlist import Playlist
from ov_radio.models.radio import Radio
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import build_added_answer, build_ids_filter, create_song, make_source_form
from ov_radio.testing.http_test_case import HttpTestCase
from ov_radio.workers.pipelines.discover_worker import get_discover_worker


def build_change(saved: list[int], deleted: list[int]) -> dict[str, Any]:
    # The message of the WS hub that tells the front which radios changed
    return {
        "kind": "radios",
        "saved": saved,
        "deleted": deleted,
    }


def build_songs_body(radio_id: int, song_ids: list[int]) -> dict[str, Any]:
    return {
        "id": radio_id,
        "song_ids": song_ids,
    }


def build_add_body(radio_id: int, list_filter: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": radio_id,
        "filter": list_filter,
    }


class FakeSuggestModule(Module):
    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        return []


class FakeUserAccount(ExternalAccount):
    NAME = "useraccount"
    SCOPES = (AccountScope.USER,)


class FakeAccountSuggestModule(FakeSuggestModule):
    ACCOUNTS = (FakeUserAccount,)


class FakeDownloadModule(Module):
    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form("fakesource.test")]

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> bool:
        return False


def read_work_id(work: Work) -> int:
    return work.id


class TestRadios(HttpTestCase):
    # A radio is its own object with its own queue, shared as a playlist is, and it never expires: it is deleted whole or
    # song by song

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.owner_id = await self.create_user("owner", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        self.other_id = await self.create_user("other", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        self.viewer_id = await self.create_user("viewer", [Permission.LIBRARY_VIEW])
        self.song_ids = []
        for title in ("Alpha", "Bravo", "Charlie", "Delta", "Echo"):
            self.song_ids.append(await create_song(title))
        self.queue = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, self.queue)
        # There, but off until a test starts it
        self.suggester = self.add_module("suggester", FakeSuggestModule())

    # region Helpers

    async def make_radio(self, name: str = "Mix") -> int:
        await self.log_in("owner")
        response = await self.client.post("/radios/save", json=[{"name": name}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    async def scroll_songs(self, radio_id: int, **extra: Any) -> dict[str, Any]:
        body = {"id": radio_id}
        body.update(extra)
        response = await self.client.request("QUERY", "/radios/songs", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()

    async def list_titles(self, radio_id: int) -> list[str]:
        titles = []
        for item in (await self.scroll_songs(radio_id))["items"]:
            titles.append(item["title"])
        return titles

    async def add_songs(self, radio_id: int, song_ids: list[int]) -> httpx.Response:
        return await self.add_songs_by_filter(radio_id, build_ids_filter(song_ids))

    async def add_songs_by_filter(self, radio_id: int, list_filter: dict[str, Any]) -> httpx.Response:
        return await self.client.post("/radios/songs/add", json=build_add_body(radio_id, list_filter))

    def drain_messages(self) -> list[dict[str, Any]]:
        messages = []
        while not self.queue.empty():
            messages.append(self.queue.get_nowait())
        return messages

    # endregion

    async def test_a_radio_is_made_with_its_maker_as_editor_and_has_no_expiry(self) -> None:
        radio_id = await self.make_radio()

        response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
        row = response.json()[0]
        self.assertNotIn("user_id", row)
        self.assertEqual(row["radio_users"][0]["user_id"], self.owner_id)
        self.assertTrue(row["radio_users"][0]["can_edit"])
        self.assertTrue(row["can_edit"])
        self.assertEqual(row["name"], "Mix")
        self.assertEqual(row["song_count"], 0)
        self.assertFalse(row["is_discovering"])
        self.assertFalse(row["is_loading_source"])
        self.assertNotIn("expires_at", row)
        self.assertNotIn("expires_at", Radio.__table__.columns)
        self.assertNotIn("expires_at", Playlist.__table__.columns)

    async def test_a_new_radio_needs_a_name_and_its_user_is_not_sent(self) -> None:
        await self.log_in("owner")

        response = await self.client.post("/radios/save", json=[{"name": " "}])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "A new Radio needs a name"})
        item = {
            "name": "Mine",
            "user_id": self.other_id,
        }
        response = await self.client.post("/radios/save", json=[item])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "'user_id' cannot be saved in radios"})

    async def test_the_list_has_only_the_radios_the_user_sees_whatever_the_filter_says(self) -> None:
        mine_id = await self.make_radio("Mine")
        await self.log_in("other")
        response = await self.client.post("/radios/save", json=[{"name": "Theirs"}])
        theirs_id = response.json()[0]["id"]

        body = {"filter": {"filters": {"visible_to_user_id": self.owner_id}}}
        response = await self.client.request("QUERY", "/radios/list", json=body)
        self.assertEqual([row["id"] for row in response.json()["items"]], [theirs_id])
        await self.log_in("owner")
        response = await self.client.request("QUERY", "/radios/list", json={"filter": {"search": "mine"}})
        self.assertEqual([row["id"] for row in response.json()["items"]], [mine_id])

    async def test_for_anybody_else_it_does_not_exist(self) -> None:
        radio_id = await self.make_radio()
        await self.log_in("other")
        songs = build_songs_body(radio_id, [self.song_ids[0]])
        add = build_add_body(radio_id, build_ids_filter([self.song_ids[0]]))
        rename = {
            "id": radio_id,
            "name": "Taken",
        }
        source = {
            "id": radio_id,
            "type": "test",
            "ref": {},
        }
        auto_discover = {
            "id": radio_id,
            "enabled": True,
            "below": 3,
            "count": 5,
            "module": "suggester",
            "account": "mine",
        }
        calls = {
            "find": ("QUERY", "/radios/find", {"ids": [radio_id]}),
            "songs": ("QUERY", "/radios/songs", {"id": radio_id}),
            "save": ("POST", "/radios/save", [rename]),
            "add": ("POST", "/radios/songs/add", add),
            "remove": ("DELETE", "/radios/songs/remove", songs),
            "delete": ("DELETE", "/radios/delete", {"ids": [radio_id]}),
            "source": ("POST", "/radios/sources/add", source),
            "discover": ("POST", "/radios/discover", {"id": radio_id, "count": 5, "module": "suggester"}),
            "auto_discover": ("POST", "/radios/auto-discover", auto_discover),
        }
        for name, (method, path, body) in calls.items():
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, 404, msg=name + " " + response.text)
        await self.log_in("owner")
        response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
        self.assertEqual(response.status_code, 200)

    async def test_the_songs_go_to_the_end_in_order_without_repeats(self) -> None:
        radio_id = await self.make_radio()
        alpha, bravo, charlie, delta, echo = self.song_ids

        response = await self.add_songs(radio_id, [alpha, bravo, charlie])
        self.assertEqual(response.json(), build_added_answer(3, 3))
        response = await self.add_songs(radio_id, [bravo, delta, delta])
        self.assertEqual(response.json(), build_added_answer(1, 2))

        self.assertEqual(await self.list_titles(radio_id), ["Alpha", "Bravo", "Charlie", "Delta"])
        items = (await self.scroll_songs(radio_id))["items"]
        self.assertEqual([item["radio_origin"] for item in items], [RadioSongOrigin.HAND] * 4)
        self.assertEqual([item["expires_at"] for item in items], [None] * 4)

    async def test_the_queue_is_read_by_cursor(self) -> None:
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, self.song_ids)

        first = await self.scroll_songs(radio_id, limit=2)
        self.assertEqual([item["title"] for item in first["items"]], ["Alpha", "Bravo"])
        self.assertEqual(first["total"], 5)
        second = await self.scroll_songs(radio_id, limit=2, cursor=first["next_cursor"])
        self.assertEqual([item["title"] for item in second["items"]], ["Charlie", "Delta"])
        third = await self.scroll_songs(radio_id, limit=2, cursor=second["next_cursor"])
        self.assertEqual([item["title"] for item in third["items"]], ["Echo"])
        self.assertIsNone(third["next_cursor"])

    async def test_a_song_removed_leaves_the_others_in_their_order_and_comes_back_at_the_end(self) -> None:
        radio_id = await self.make_radio()
        alpha, bravo, charlie, delta, echo = self.song_ids
        await self.add_songs(radio_id, [alpha, bravo, charlie])

        response = await self.client.request("DELETE", "/radios/songs/remove", json=build_songs_body(radio_id, [bravo]))
        self.assertEqual(response.json(), {"removed": 1})
        self.assertEqual(await self.list_titles(radio_id), ["Alpha", "Charlie"])
        await self.add_songs(radio_id, [bravo])
        self.assertEqual(await self.list_titles(radio_id), ["Alpha", "Charlie", "Bravo"])
        async with session_factory() as session:
            self.assertEqual(len(await SongService(session).find_by_ids([bravo])), 1)

    async def test_a_song_in_the_trash_or_missing_is_not_matched_by_the_filter(self) -> None:
        radio_id = await self.make_radio()
        async with session_factory() as session:
            await SongService(session).delete([self.song_ids[0]], trash=True)

        response = await self.add_songs(radio_id, [self.song_ids[0], self.song_ids[1], 999999])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), build_added_answer(1, 1))
        response = await self.add_songs(radio_id, [999999])
        self.assertEqual(response.json(), build_added_answer(0, 0))
        self.assertEqual(await self.list_titles(radio_id), ["Bravo"])

    async def test_the_songs_of_a_filter_go_in_by_its_sort_and_direction(self) -> None:
        radio_id = await self.make_radio()
        list_filter = build_ids_filter(self.song_ids)
        list_filter["sort"] = "title"
        list_filter["direction"] = "desc"

        response = await self.add_songs_by_filter(radio_id, list_filter)

        self.assertEqual(response.json(), build_added_answer(5, 5))
        self.assertEqual(await self.list_titles(radio_id), ["Echo", "Delta", "Charlie", "Bravo", "Alpha"])

    async def test_a_filter_is_read_in_batches_that_follow_each_other(self) -> None:
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, [self.song_ids[1]])

        with patch("ov_radio.services.crud.radio_service.FILTER_ADD_BATCH_SIZE", 2):
            response = await self.add_songs_by_filter(radio_id, build_ids_filter(self.song_ids))

        self.assertEqual(response.json(), build_added_answer(4, 5))
        self.assertEqual(await self.list_titles(radio_id), ["Bravo", "Alpha", "Charlie", "Delta", "Echo"])

    async def test_a_filter_with_a_sort_that_has_no_cursor_or_an_unknown_one_is_refused(self) -> None:
        radio_id = await self.make_radio()
        list_filter = build_ids_filter(self.song_ids)

        list_filter["sort"] = "random"
        response = await self.add_songs_by_filter(radio_id, list_filter)
        self.assertEqual(response.status_code, 422, msg=response.text)
        list_filter["sort"] = "colour"
        response = await self.add_songs_by_filter(radio_id, list_filter)
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": "Song has no sort 'colour'"})
        self.assertEqual(await self.list_titles(radio_id), [])

    async def test_a_radio_the_user_sees_but_cannot_edit_is_refused(self) -> None:
        radio_id = await self.make_radio()
        mode = {
            "id": radio_id,
            "mode": "public",
        }
        response = await self.client.post("/radios/mode", json=mode)
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.log_in("other")

        response = await self.add_songs(radio_id, [self.song_ids[0]])

        self.assertEqual(response.status_code, 403, msg=response.text)
        self.assertEqual(response.json(), {"detail": f"Radios [{radio_id}] are read only for you"})
        await self.log_in("owner")
        self.assertEqual(await self.list_titles(radio_id), [])

    async def test_the_song_count_does_not_count_the_deleted_songs(self) -> None:
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, self.song_ids[:3])

        response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
        self.assertEqual(response.json()[0]["song_count"], 3)
        async with session_factory() as session:
            await SongService(session).delete([self.song_ids[0]], trash=False)
        response = await self.client.request("QUERY", "/radios/list", json={})
        self.assertEqual(response.json()["items"][0]["song_count"], 2)

    async def test_the_changes_of_a_queue_are_announced_and_a_deleted_song_announces_the_radios_that_lost_it(self) -> None:
        radio_id = await self.make_radio()
        self.drain_messages()

        await self.add_songs(radio_id, self.song_ids[:2])
        self.assertEqual(self.drain_messages(), [build_change([radio_id], [])])
        await self.add_songs(radio_id, self.song_ids[:2])
        self.assertEqual(self.drain_messages(), [])

        async with session_factory() as session:
            await SongService(session).delete([self.song_ids[0]], trash=True)
        self.assertIn(build_change([radio_id], []), self.drain_messages())
        async with session_factory() as session:
            await SongService(session).delete([self.song_ids[1]], trash=False)
        self.assertIn(build_change([radio_id], []), self.drain_messages())
        self.assertEqual(await self.list_titles(radio_id), [])

    async def test_a_song_merged_into_another_keeps_its_place_in_the_queue(self) -> None:
        radio_id = await self.make_radio()
        alpha, bravo, charlie, delta, echo = self.song_ids
        await self.add_songs(radio_id, [alpha, bravo, charlie])
        self.drain_messages()

        async with session_factory() as session:
            await SongService(session).merge(delta, [bravo])

        self.assertEqual(await self.list_titles(radio_id), ["Alpha", "Delta", "Charlie"])
        self.assertIn(build_change([radio_id], []), self.drain_messages())

        # Both were in the queue: the one that stays is not twice
        await self.add_songs(radio_id, [echo])
        async with session_factory() as session:
            await SongService(session).merge(delta, [echo])
        self.assertEqual(await self.list_titles(radio_id), ["Alpha", "Delta", "Charlie"])

    async def test_a_radio_deleted_whole_takes_its_queue_and_its_discover_and_leaves_the_songs(self) -> None:
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, self.song_ids[:2])
        work = {
            "type": WorkType.ADD_DISCOVER,
            "payload": self.build_discover_payload(radio_id),
            "run_at": datetime(2030, 1, 1),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([work])
        self.drain_messages()

        response = await self.client.request("DELETE", "/radios/delete", json={"ids": [radio_id]})

        self.assertEqual(response.status_code, 204)
        self.assertIn(build_change([], [radio_id]), self.drain_messages())
        async with session_factory() as session:
            self.assertEqual(await RadioService(session).find_plain_by_ids([radio_id]), [])
            self.assertEqual(len(await SongService(session).find_by_ids(self.song_ids)), 5)
        response = await self.client.request("QUERY", "/radios/songs", json={"id": radio_id})
        self.assertEqual(response.status_code, 404)

        await get_discover_worker().run_work(works[0].id)
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_by_ids([works[0].id]), [])

    async def test_the_user_that_is_the_only_editor_of_a_radio_is_not_deleted_until_it_has_another(self) -> None:
        await self.log_in("viewer")
        response = await self.client.post("/radios/save", json=[{"name": "Kept"}])
        radio_id = response.json()[0]["id"]

        async with session_factory() as session:
            with self.assertRaises(InvalidInputError) as raised:
                await UserService(session).delete([self.viewer_id])
        self.assertEqual(str(raised.exception), f"The radios [{radio_id}] would have no editor: give them another first")

        async with session_factory() as session:
            self.assertEqual(len(await RadioService(session).find_plain_by_ids([radio_id])), 1)

    async def test_without_library_add_a_user_makes_radios_and_fills_them_by_hand_but_brings_nothing(self) -> None:
        await self.log_in("viewer")
        response = await self.client.post("/radios/save", json=[{"name": "Quiet"}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        radio_id = response.json()[0]["id"]

        self.assertEqual((await self.add_songs(radio_id, [self.song_ids[0]])).status_code, 200)
        source = {
            "id": radio_id,
            "type": "test",
            "ref": {},
        }
        response = await self.client.post("/radios/sources/add", json=source)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Missing permission library.add"})
        response = await self.client.post("/radios/discover", json={"id": radio_id, "count": 5, "module": "suggester"})
        self.assertEqual(response.status_code, 403)

    async def test_the_discover_and_the_source_are_accepted_and_the_radio_says_they_wait(self) -> None:
        await self.start_suggester()
        await get_module_registry().start_module(self.add_module("downloader", FakeDownloadModule()))
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, [self.song_ids[0]])
        source = {
            "id": radio_id,
            "type": "fakesource.test",
            "ref": {"keys": []},
        }

        for expected in (True, False):
            response = await self.client.post("/radios/discover", json={"id": radio_id, "count": 5, "module": "suggester"})
            self.assertEqual(response.status_code, 202, msg=response.text)
            self.assertEqual(response.json(), {"queued": expected})
            response = await self.client.post("/radios/sources/add", json=source)
            self.assertEqual(response.status_code, 202, msg=response.text)
            self.assertEqual(response.json(), {"queued": expected})

        response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
        self.assertTrue(response.json()[0]["is_discovering"])
        self.assertTrue(response.json()[0]["is_loading_source"])
        response = await self.client.request("QUERY", "/radios/list", json={})
        self.assertTrue(response.json()["items"][0]["is_discovering"])
        self.assertTrue(response.json()["items"][0]["is_loading_source"])
        works = await self.list_radio_works(radio_id)
        self.assertEqual([work.type for work in works], [WorkType.ADD_DISCOVER, WorkType.RADIO_SOURCE])

    async def test_the_radio_is_discovering_until_its_discover_ends(self) -> None:
        radio_id = await self.make_radio()
        item = {
            "type": WorkType.ADD_DISCOVER,
            "payload": self.build_discover_payload(radio_id),
            "run_at": datetime(2030, 1, 1),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        self.drain_messages()

        async def read_is_discovering() -> bool:
            response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
            return response.json()[0]["is_discovering"]

        self.assertTrue(await read_is_discovering())
        await get_discover_worker().finish_work(works[0], {"song_ids": []}, None)
        self.assertIn(build_change([radio_id], []), self.drain_messages())
        self.assertFalse(await read_is_discovering())

    def build_discover_payload(self, radio_id: int) -> dict[str, Any]:
        return {
            "radio_id": radio_id,
            "count": 5,
            "module": "suggester",
            "suggest_account_user_id": None,
            "account_user_id": None,
        }

    async def list_radio_works(self, radio_id: int) -> list[Work]:
        # The open discovers and loads of sources of the radio, in the order they were asked for
        async with session_factory() as session:
            work_service = WorkService(session)
            works = await work_service.find_open_works_by_radio_ids(WorkType.ADD_DISCOVER, [radio_id])
            works.extend(await work_service.find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, [radio_id]))
        works.sort(key=read_work_id)
        return works

    # region Discover

    async def start_suggester(self) -> None:
        await get_module_registry().start_module(self.suggester)

    async def post_auto_discover(self, radio_id: int, **extra: Any) -> httpx.Response:
        body = {
            "id": radio_id,
            "enabled": False,
            "below": 3,
            "count": 5,
            "module": "suggester",
            "account": "keep",
        }
        body.update(extra)
        return await self.client.post("/radios/auto-discover", json=body)

    async def share_with_other_as_editor(self, radio_id: int) -> None:
        users = [
            {"user_id": self.owner_id, "can_edit": True},
            {"user_id": self.other_id, "can_edit": True},
        ]
        response = await self.client.post("/radios/save", json=[{"id": radio_id, "users": users}])
        self.assertEqual(response.status_code, 200, msg=response.text)

    async def find_radio_row(self, radio_id: int) -> dict[str, Any]:
        response = await self.client.request("QUERY", "/radios/find", json={"ids": [radio_id]})
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]

    async def test_a_new_radio_has_the_automatic_discover_off_with_its_defaults(self) -> None:
        radio_id = await self.make_radio()

        row = await self.find_radio_row(radio_id)

        self.assertFalse(row["auto_discover"])
        self.assertEqual(row["auto_discover_below"], 3)
        self.assertEqual(row["auto_discover_count"], 5)
        self.assertEqual(row["auto_discover_module"], "suggester")
        self.assertIsNone(row["auto_discover_user_id"])
        self.assertIsNone(row["auto_discover_user_name"])
        self.assertNotIn("auto_discover_user", row)

    async def test_the_automatic_discover_is_not_saved_by_the_save_route(self) -> None:
        radio_id = await self.make_radio()

        for field in ("auto_discover", "auto_discover_below", "auto_discover_count", "auto_discover_module",
                      "auto_discover_user_id"):
            response = await self.client.post("/radios/save", json=[{"id": radio_id, field: 1}])
            self.assertEqual(response.status_code, 422, msg=field)
            self.assertEqual(response.json(), {"detail": f"'{field}' cannot be saved in radios"})

    async def test_the_discover_needs_a_count_inside_the_limits(self) -> None:
        await self.start_suggester()
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, [self.song_ids[0]])

        response = await self.client.post("/radios/discover", json={"id": radio_id, "module": "suggester"})
        self.assertEqual(response.status_code, 422, msg=response.text)
        for count in (0, -1, 51):
            response = await self.client.post("/radios/discover", json={"id": radio_id, "count": count, "module": "suggester"})
            self.assertEqual(response.status_code, 422, msg=response.text)
            self.assertEqual(response.json(), {"detail": "The songs of a discover are from 1 to 50"})
        self.assertEqual(await self.list_radio_works(radio_id), [])

        for count in (1, 50):
            response = await self.client.post("/radios/discover", json={"id": radio_id, "count": count, "module": "suggester"})
            self.assertEqual(response.status_code, 202, msg=response.text)

    async def test_the_discover_asks_its_suggest_with_no_account_and_the_rest_with_the_one_of_who_asks(self) -> None:
        await self.start_suggester()
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, [self.song_ids[0]])
        async with session_factory() as session:
            await RadioService(session).add_songs(radio_id, self.song_ids[1:3], RadioSongOrigin.DISCOVERED)

        response = await self.client.post("/radios/discover", json={"id": radio_id, "count": 4, "module": "suggester"})

        self.assertEqual(response.json(), {"queued": True})
        works = await self.list_radio_works(radio_id)
        self.assertEqual(len(works), 1)
        expected_payload = {
            "radio_id": radio_id,
            "count": 4,
            "module": "suggester",
            "suggest_account_user_id": None,
            "account_user_id": self.owner_id,
        }
        self.assertEqual(works[0].payload, expected_payload)

    async def test_the_modules_to_discover_with_are_the_running_ones_and_say_whether_they_use_an_account(self) -> None:
        other = self.add_module("withaccount", FakeAccountSuggestModule())
        await get_module_registry().start_module(other)
        with_account = {
            "name": "withaccount",
            "has_user_accounts": True,
        }
        without_account = {
            "name": "suggester",
            "has_user_accounts": False,
        }

        await self.log_in("owner")
        response = await self.client.request("QUERY", "/radios/discover/modules", json={})
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), [with_account])

        await self.start_suggester()
        response = await self.client.request("QUERY", "/radios/discover/modules", json={})
        self.assertEqual(response.json(), [without_account, with_account])

        await self.log_in("viewer")
        response = await self.client.request("QUERY", "/radios/discover/modules", json={})
        self.assertEqual(response.status_code, 403)

    async def test_the_module_of_the_radio_is_saved_and_kept_while_it_is_off(self) -> None:
        await self.start_suggester()
        other = self.add_module("withaccount", FakeAccountSuggestModule())
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, [self.song_ids[0]])

        # The chosen one is off: the radio keeps it and discovers nothing, though the default one is running
        response = await self.post_auto_discover(radio_id, enabled=True, module="withaccount")
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()["auto_discover_module"], "withaccount")
        self.assertEqual(await self.list_radio_works(radio_id), [])
        response = await self.client.post("/radios/discover", json={"id": radio_id, "count": 5, "module": "withaccount"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "withaccount is not a running module that suggests songs"})

        await get_module_registry().start_module(other)
        await self.post_auto_discover(radio_id, enabled=True, module="withaccount")
        works = await self.list_radio_works(radio_id)
        self.assertEqual([work.payload["module"] for work in works], ["withaccount"])

        response = await self.post_auto_discover(radio_id, module="nobody")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "nobody is not a module that suggests songs"})

    async def test_the_auto_discover_is_for_the_editors_with_library_add(self) -> None:
        radio_id = await self.make_radio()
        users = [
            {"user_id": self.owner_id, "can_edit": True},
            {"user_id": self.viewer_id, "can_edit": False},
        ]
        await self.client.post("/radios/save", json=[{"id": radio_id, "users": users}])

        # A reader of the radio is refused, and somebody it is not shared with does not see it
        await self.log_in("viewer")
        response = await self.post_auto_discover(radio_id, enabled=True)
        self.assertEqual(response.status_code, 403)
        await self.log_in("other")
        response = await self.post_auto_discover(radio_id, enabled=True)
        self.assertEqual(response.status_code, 404)
        await self.log_in("owner")
        self.assertFalse((await self.find_radio_row(radio_id))["auto_discover"])

        # An editor without library.add is refused too
        editor_id = await self.create_user("editor", [Permission.LIBRARY_VIEW])
        users.append({"user_id": editor_id, "can_edit": True})
        await self.client.post("/radios/save", json=[{"id": radio_id, "users": users}])
        await self.log_in("editor")
        response = await self.post_auto_discover(radio_id, enabled=True)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Missing permission library.add"})

    async def test_the_auto_discover_numbers_have_limits(self) -> None:
        radio_id = await self.make_radio()

        for below in (0, 21):
            response = await self.post_auto_discover(radio_id, below=below)
            self.assertEqual(response.status_code, 422, msg=response.text)
            self.assertEqual(response.json(),
                             {"detail": "The songs ahead that start the automatic discover are from 1 to 20"})
        for count in (0, 51):
            response = await self.post_auto_discover(radio_id, count=count)
            self.assertEqual(response.status_code, 422, msg=response.text)
            self.assertEqual(response.json(), {"detail": "The songs of a discover are from 1 to 50"})
        response = await self.post_auto_discover(radio_id, account="everybody")
        self.assertEqual(response.status_code, 422)
        self.assertFalse((await self.find_radio_row(radio_id))["auto_discover"])

        response = await self.post_auto_discover(radio_id, enabled=True, below=20, count=50)
        self.assertEqual(response.status_code, 200, msg=response.text)
        response = await self.post_auto_discover(radio_id, enabled=True, below=1, count=1)
        self.assertEqual(response.status_code, 200, msg=response.text)

    async def test_the_auto_discover_is_saved_and_answers_the_radio_with_the_name_of_its_user(self) -> None:
        radio_id = await self.make_radio()
        self.drain_messages()

        response = await self.post_auto_discover(radio_id, enabled=True, below=7, count=12, account="mine")

        self.assertEqual(response.status_code, 200, msg=response.text)
        row = response.json()
        self.assertEqual(row["id"], radio_id)
        self.assertTrue(row["auto_discover"])
        self.assertEqual(row["auto_discover_below"], 7)
        self.assertEqual(row["auto_discover_count"], 12)
        self.assertEqual(row["auto_discover_user_id"], self.owner_id)
        self.assertEqual(row["auto_discover_user_name"], "owner")
        self.assertNotIn("auto_discover_user", row)
        self.assertNotIn("password", str(row))
        self.assertIn(build_change([radio_id], []), self.drain_messages())
        self.assertEqual(await self.find_radio_row(radio_id), row)
        response = await self.client.request("QUERY", "/radios/list", json={})
        self.assertEqual(response.json()["items"][0]["auto_discover_user_name"], "owner")

    async def test_the_account_of_the_auto_discover_is_kept_taken_or_left(self) -> None:
        radio_id = await self.make_radio()
        await self.share_with_other_as_editor(radio_id)
        await self.post_auto_discover(radio_id, enabled=True, account="mine")

        # Another editor that saves the account as it is leaves the first user
        await self.log_in("other")
        response = await self.post_auto_discover(radio_id, enabled=True, below=4, account="keep")
        self.assertEqual(response.json()["auto_discover_user_id"], self.owner_id)
        self.assertEqual(response.json()["auto_discover_user_name"], "owner")
        self.assertEqual(response.json()["auto_discover_below"], 4)

        # It takes the account over with mine, and the server's with none
        response = await self.post_auto_discover(radio_id, enabled=True, account="mine")
        self.assertEqual(response.json()["auto_discover_user_id"], self.other_id)
        self.assertEqual(response.json()["auto_discover_user_name"], "other")
        await self.log_in("owner")
        response = await self.post_auto_discover(radio_id, enabled=True, account="none")
        self.assertIsNone(response.json()["auto_discover_user_id"])
        self.assertIsNone(response.json()["auto_discover_user_name"])
        response = await self.post_auto_discover(radio_id, enabled=False, account="keep")
        self.assertIsNone(response.json()["auto_discover_user_id"])
        self.assertFalse(response.json()["auto_discover"])

    async def test_deleting_the_user_of_the_account_leaves_the_automatic_discover_with_the_accounts_of_the_server(self) -> None:
        radio_id = await self.make_radio()
        await self.share_with_other_as_editor(radio_id)
        await self.log_in("other")
        await self.post_auto_discover(radio_id, enabled=True, account="mine")
        await self.log_in("owner")

        async with session_factory() as session:
            await UserService(session).delete([self.other_id])

        row = await self.find_radio_row(radio_id)
        self.assertTrue(row["auto_discover"])
        self.assertIsNone(row["auto_discover_user_id"])
        self.assertIsNone(row["auto_discover_user_name"])

    async def test_switching_the_automatic_discover_on_looks_at_once_whether_the_queue_is_short(self) -> None:
        await self.start_suggester()
        radio_id = await self.make_radio()
        await self.add_songs(radio_id, self.song_ids[:2])

        await self.post_auto_discover(radio_id, enabled=False, below=3, count=6)
        self.assertEqual(await self.list_radio_works(radio_id), [])
        await self.post_auto_discover(radio_id, enabled=True, below=3, count=6, account="mine")

        works = await self.list_radio_works(radio_id)
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].type, WorkType.ADD_DISCOVER)
        expected_payload = {
            "radio_id": radio_id,
            "count": 6,
            "module": "suggester",
            "suggest_account_user_id": self.owner_id,
            "account_user_id": self.owner_id,
        }
        self.assertEqual(works[0].payload, expected_payload)

    # endregion

    async def test_without_login_nothing_is_answered(self) -> None:
        response = await self.client.request("QUERY", "/radios/list", json={})
        self.assertEqual(response.status_code, 401)
