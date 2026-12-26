from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from fastapi import FastAPI
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission, User
from ov_radio.modules.access.module_key_access import ModuleKeyAccess
from ov_radio.services.crud.api_key_service import ApiKeyService
from ov_radio.services.crud.user_service import UserService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song
from ov_radio.testing.module_test_case import ModuleTestCase

from ..controllers.mcp_router import McpRouter
from ..server.mcp_caller import set_caller

MODULE_DIR = Path(__file__).resolve().parents[1]

VIEWER = "viewer"
EDITOR = "editor"
BLIND = "blind"
OUTSIDER = "outsider"
PASSWORD = "test password"

TOOL_NAMES = {
    "search_songs",
    "get_songs",
    "update_songs",
    "find_song_candidates",
    "pick_song_candidate",
    "search_artists",
    "update_artists",
    "merge_artists",
    "search_albums",
    "update_albums",
}


async def create_user(name: str, permissions: list[Permission]) -> int:
    values = []
    for permission in permissions:
        values.append(permission.value)
    item = {
        "name": name,
        "password": PASSWORD,
        "permissions": values,
    }
    async with session_factory() as session:
        users = await UserService(session).save([item])
    return users[0].id


class McpModuleTestCase(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.addAsyncCleanup(self.module.stop_module)
        self.user_ids = {
            VIEWER: await create_user(VIEWER, [Permission.LIBRARY_VIEW]),
            EDITOR: await create_user(EDITOR, [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT]),
            BLIND: await create_user(BLIND, []),
            OUTSIDER: await create_user(OUTSIDER, [Permission.LIBRARY_VIEW]),
        }
        # Every user has a key that opens this module, but the outsider, whose key opens only Subsonic
        self.keys = {}
        for name in self.user_ids:
            modules = [self.module.name]
            if name == OUTSIDER:
                modules = ["subsonic"]
            async with session_factory() as session:
                _, key = await ApiKeyService(session).create_key(self.user_ids[name], name, modules)
            self.keys[name] = key
        self.artist_id = await create_artist("Mägo de Oz")
        self.album_id = await create_album("Finisterra", self.artist_id, [])
        self.song_id = await create_song("Hasta que el cuerpo aguante", self.artist_id, self.album_id)

    async def call_tool(self, user_name: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        # The tool run straight on the server of the module, as the user
        async with session_factory() as session:
            users = await UserService(session).find_by_ids([self.user_ids[user_name]])
            set_caller(users[0], session)
            result = await self.module.server_runner.server.call_tool(name, arguments)
        self.assertFalse(result.is_error, result.content)
        return result.structured_content


class TestMcpTools(McpModuleTestCase):

    async def test_search_songs_shows_artist_and_album(self) -> None:
        page = await self.call_tool(VIEWER, "search_songs", {"search": "cuerpo"})
        self.assertEqual(page["total"], 1)
        song = page["songs"][0]
        self.assertEqual(song["title"], "Hasta que el cuerpo aguante")
        self.assertEqual(song["artists"][0]["name"], "Mägo de Oz")
        self.assertEqual(song["albums"][0]["name"], "Finisterra")

    async def test_get_songs_of_a_missing_id_is_a_tool_error(self) -> None:
        with self.assertRaises(ToolError) as context:
            await self.call_tool(VIEWER, "get_songs", {"ids": [self.song_id, 999]})
        self.assertIn("999", str(context.exception))

    async def test_search_artists_and_albums(self) -> None:
        artists = await self.call_tool(VIEWER, "search_artists", {"search": "mago"})
        self.assertEqual(artists["artists"][0]["id"], self.artist_id)
        albums = await self.call_tool(VIEWER, "search_albums", {"search": "finis"})
        self.assertEqual(albums["albums"][0]["artists"][0]["name"], "Mägo de Oz")

    async def test_limit_over_the_maximum_is_a_tool_error(self) -> None:
        with self.assertRaises(ToolError):
            await self.call_tool(VIEWER, "search_songs", {"limit": 1000})

    async def test_viewer_cannot_edit(self) -> None:
        item = {
            "id": self.artist_id,
            "name": "Nope",
        }
        with self.assertRaises(ToolError) as context:
            await self.call_tool(VIEWER, "update_artists", {"artists": [item]})
        self.assertIn("cannot edit", str(context.exception))

    async def test_editor_renames_an_artist(self) -> None:
        item = {
            "id": self.artist_id,
            "name": "Mägo de Oz (band)",
        }
        result = await self.call_tool(EDITOR, "update_artists", {"artists": [item]})
        self.assertEqual(result["artists"][0]["name"], "Mägo de Oz (band)")

    async def test_editor_sets_the_album_year(self) -> None:
        item = {
            "id": self.album_id,
            "year": 2000,
        }
        result = await self.call_tool(EDITOR, "update_albums", {"albums": [item]})
        self.assertEqual(result["albums"][0]["year"], 2000)
        song = (await self.call_tool(VIEWER, "get_songs", {"ids": [self.song_id]}))["songs"][0]
        self.assertEqual(song["albums"][0]["year"], 2000)

    async def test_editor_renames_a_song(self) -> None:
        item = {
            "id": self.song_id,
            "title": "Hasta que el cuerpo aguante (live)",
        }
        result = await self.call_tool(EDITOR, "update_songs", {"songs": [item]})
        self.assertEqual(result["songs"][0]["title"], "Hasta que el cuerpo aguante (live)")
        self.assertEqual(result["songs"][0]["artists"][0]["artist_id"], self.artist_id)

    async def test_editor_marks_a_song_as_a_variant(self) -> None:
        item = {
            "id": self.song_id,
            "variant": "nightcore",
        }
        result = await self.call_tool(EDITOR, "update_songs", {"songs": [item]})
        self.assertEqual(result["songs"][0]["variant"], "nightcore")
        item["variant"] = None
        result = await self.call_tool(EDITOR, "update_songs", {"songs": [item]})
        self.assertIsNone(result["songs"][0]["variant"])

    async def test_editor_changes_the_artist_of_a_song(self) -> None:
        other_artist_id = await create_artist("WALK THE MOON")
        artist_entry = {
            "artist_id": other_artist_id,
            "is_primary": True,
        }
        item = {
            "id": self.song_id,
            "artists": [artist_entry],
        }
        await self.call_tool(EDITOR, "update_songs", {"songs": [item]})
        song = (await self.call_tool(VIEWER, "get_songs", {"ids": [self.song_id]}))["songs"][0]
        names = []
        for artist in song["artists"]:
            names.append(artist["name"])
        self.assertEqual(names, ["WALK THE MOON"])

    async def test_null_album_name_is_a_tool_error(self) -> None:
        item = {
            "id": self.album_id,
            "name": None,
        }
        with self.assertRaises(ToolError):
            await self.call_tool(EDITOR, "update_albums", {"albums": [item]})

    async def test_field_out_of_the_tool_is_a_tool_error(self) -> None:
        item = {
            "id": self.song_id,
            "file": "local://elsewhere.opus",
        }
        with self.assertRaises(ToolError) as context:
            await self.call_tool(EDITOR, "update_songs", {"songs": [item]})
        self.assertIn("'file' cannot be edited", str(context.exception))

    async def test_item_without_id_is_a_tool_error(self) -> None:
        item = {
            "name": "New",
        }
        with self.assertRaises(ToolError):
            await self.call_tool(EDITOR, "update_artists", {"artists": [item]})

    async def test_song_with_two_primary_artists_is_a_tool_error(self) -> None:
        other_artist_id = await create_artist("Leo Jiménez")
        first_entry = {
            "artist_id": self.artist_id,
            "is_primary": True,
        }
        second_entry = {
            "artist_id": other_artist_id,
            "is_primary": True,
        }
        item = {
            "id": self.song_id,
            "artists": [first_entry, second_entry],
        }
        with self.assertRaises(ToolError):
            await self.call_tool(EDITOR, "update_songs", {"songs": [item]})

    async def test_merge_into_itself_is_a_tool_error(self) -> None:
        with self.assertRaises(ToolError):
            arguments = {
                "into": self.artist_id,
                "ids": [self.artist_id],
            }
            await self.call_tool(EDITOR, "merge_artists", arguments)

    async def test_editor_merges_artists(self) -> None:
        duplicate_id = await create_artist("Mägo de Oz Band")
        await create_song("Fiesta pagana", duplicate_id, None)
        arguments = {
            "into": self.artist_id,
            "ids": [duplicate_id],
        }
        result = await self.call_tool(EDITOR, "merge_artists", arguments)
        self.assertEqual(result["artist"]["id"], self.artist_id)
        page = await self.call_tool(VIEWER, "search_songs", {"search": "pagana"})
        self.assertEqual(page["songs"][0]["artists"][0]["artist_id"], self.artist_id)


class TestMcpRoute(McpModuleTestCase):
    # The route of the module over HTTP with the keys of the core: this is what a client sees

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        router = McpRouter(self.module.api_keys, self.module.server_runner)
        app = FastAPI()
        app.include_router(router.build_router())
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def post_rpc(self, user_name: str | None, method: str, params: dict[str, Any]) -> httpx.Response:
        headers = {
            "Accept": "application/json, text/event-stream",
        }
        if user_name is not None:
            headers["Authorization"] = "Bearer " + self.keys[user_name]
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        return await self.client.post("/mcp", json=body, headers=headers)

    async def call_tool_over_http(self, user_name: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        params = {
            "name": name,
            "arguments": arguments,
        }
        response = await self.post_rpc(user_name, "tools/call", params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["result"]

    async def test_without_key_is_401(self) -> None:
        response = await self.post_rpc(None, "tools/list", {})
        self.assertEqual(response.status_code, 401)

    async def test_get_is_405_and_never_opens_a_stream(self) -> None:
        headers = {
            "Accept": "text/event-stream",
            "Authorization": "Bearer " + self.keys[VIEWER],
        }
        with mock.patch.object(ModuleKeyAccess, "find_user") as find_user:
            response = await asyncio.wait_for(self.client.get("/mcp", headers=headers), timeout=5)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST, DELETE")
        find_user.assert_not_called()

    async def test_wrong_key_is_401(self) -> None:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer not-a-key",
        }
        response = await self.client.post("/mcp", json={}, headers=headers)
        self.assertEqual(response.status_code, 401)

    async def test_key_of_another_module_is_401(self) -> None:
        response = await self.post_rpc(OUTSIDER, "tools/list", {})
        self.assertEqual(response.status_code, 401)

    async def test_user_that_cannot_view_is_403(self) -> None:
        response = await self.post_rpc(BLIND, "tools/list", {})
        self.assertEqual(response.status_code, 403)

    async def test_lists_the_tools(self) -> None:
        response = await self.post_rpc(VIEWER, "tools/list", {})
        self.assertEqual(response.status_code, 200, response.text)
        names = set()
        for tool in response.json()["result"]["tools"]:
            names.add(tool["name"])
        self.assertEqual(names, TOOL_NAMES)

    async def test_search_runs_as_the_user_of_the_key(self) -> None:
        result = await self.call_tool_over_http(VIEWER, "search_songs", {"search": "cuerpo"})
        page = json.loads(result["content"][0]["text"])
        self.assertEqual(page["songs"][0]["title"], "Hasta que el cuerpo aguante")

    async def test_viewer_edit_is_a_tool_error_over_http(self) -> None:
        item = {
            "id": self.artist_id,
            "name": "Nope",
        }
        result = await self.call_tool_over_http(VIEWER, "update_artists", {"artists": [item]})
        self.assertIs(result["isError"], True)

    async def test_editor_edit_over_http(self) -> None:
        item = {
            "id": self.album_id,
            "name": "Finisterra (remastered)",
        }
        result = await self.call_tool_over_http(EDITOR, "update_albums", {"albums": [item]})
        self.assertIs(result["isError"], False)
        page = json.loads(result["content"][0]["text"])
        self.assertEqual(page["albums"][0]["name"], "Finisterra (remastered)")
