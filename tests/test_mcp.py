import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

# The database lives in a temporary folder. Set before ov_radio reads its settings, unless another test module did
# already: setUpModule points DATABASE_URL and STORAGE_DIR to this one while its tests run.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.controllers.mcp import create_mcp_server  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import Album, Artist, ArtistSong, Permission, Song, SongStatus, User  # noqa: E402
from ov_radio.services.api_key_service import ApiKeyService  # noqa: E402
from ov_radio.services.user_service import UserService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_previous_database_url: str = ""
_previous_storage_dir: str = ""
IDS: dict[str, int] = {}
# Keys made in setUpModule; only sent to the app, never printed
KEYS: dict[str, str] = {}
ACCEPT = "application/json, text/event-stream"


async def seed() -> tuple[dict[str, int], dict[str, str]]:
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            editor: User = await UserService(session).create(
                "editor", "editor-password-1", [Permission.LIBRARY_VIEW, Permission.LIBRARY_MANAGE],
            )
            viewer: User = await UserService(session).create("viewer", "viewer-password-1", [Permission.LIBRARY_VIEW])
            _, editor_key = await ApiKeyService(session).create(editor, "ai")
            _, viewer_key = await ApiKeyService(session).create(viewer, "ai")
            fun = Artist(name="Fun Guns")
            session.add(fun)
            await session.flush()
            album = Album(name="Talking Is Hard", artist_id=fun.id)
            session.add(album)
            await session.flush()
            song = Song(title="Shut Up and Dance", status=SongStatus.READY, file="music/x/Shut Up.mp3", duration=199,
                        album_id=album.id)
            session.add(song)
            await session.flush()
            session.add(ArtistSong(song_id=song.id, artist_id=fun.id, sort=0))
            # Artists of their own for the artist tools, so the song tests do not see them change
            rename = Artist(name="Rename Me")
            into = Artist(name="Keep Me")
            duplicate = Artist(name="Keep  Me")
            session.add_all([rename, into, duplicate])
            await session.flush()
            await session.commit()
            ids: dict[str, int] = {
                "song": song.id, "fun": fun.id, "album": album.id,
                "rename": rename.id, "into": into.id, "duplicate": duplicate.id,
            }
            return ids, {"editor": editor_key, "viewer": viewer_key}
    finally:
        await engine.dispose()


async def rpc(key: str | None, method: str, params: dict | None = None) -> httpx.Response:
    # One JSON-RPC call to /mcp through the app, with its own engine and MCP server
    engine = create_database_engine(DATABASE_URL)
    mcp = create_mcp_server()
    place = mock.Mock()
    state: dict = {
        "engine": engine,
        "events": EventHub(present_event),
        "workers": SimpleNamespace(place=place),
        "mcp": mcp,
    }

    async def wrapped(scope, receive, send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(state)
        await app(scope, receive, send)

    headers: dict[str, str] = {"Accept": ACCEPT, "Content-Type": "application/json"}
    if key is not None:
        headers["Authorization"] = "Bearer " + key
    body: dict = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    try:
        async with mcp.session_manager.run():
            transport = httpx.ASGITransport(app=wrapped)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                if method != "initialize":
                    init: dict = {
                        "jsonrpc": "2.0", "id": 0, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "test", "version": "1"}},
                    }
                    await client.post("/mcp", json=init, headers=headers)
                return await client.post("/mcp", json=body, headers=headers)
    finally:
        await engine.dispose()


def call(key: str | None, method: str, params: dict | None = None) -> httpx.Response:
    return asyncio.run(rpc(key, method, params))


def tool(key: str, name: str, arguments: dict) -> dict:
    response: httpx.Response = call(key, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def data(result: dict) -> Any:
    # What the tool answered, as the JSON in its text content
    return json.loads(result["content"][0]["text"])


def setUpModule() -> None:
    global _previous_database_url, _previous_storage_dir, IDS, KEYS
    _previous_database_url = os.environ["DATABASE_URL"]
    _previous_storage_dir = os.environ["STORAGE_DIR"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = _TEMP.name
    get_settings.cache_clear()
    get_storage.cache_clear()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    IDS, KEYS = asyncio.run(seed())


def tearDownModule() -> None:
    os.environ["DATABASE_URL"] = _previous_database_url
    os.environ["STORAGE_DIR"] = _previous_storage_dir
    get_settings.cache_clear()
    get_storage.cache_clear()
    _TEMP.cleanup()


class McpTest(unittest.TestCase):

    def test_without_key_is_401(self) -> None:
        self.assertEqual(call(None, "tools/list").status_code, 401)

    def test_wrong_key_is_401(self) -> None:
        self.assertEqual(call("not-a-key", "tools/list").status_code, 401)

    def test_lists_the_tools(self) -> None:
        response: httpx.Response = call(KEYS["viewer"], "tools/list")
        self.assertEqual(response.status_code, 200, response.text)
        names: set[str] = {item["name"] for item in response.json()["result"]["tools"]}
        self.assertTrue({"search_songs", "update_songs", "list_workers", "add_to_playlist"} <= names, names)

    def test_search_shows_names(self) -> None:
        result: dict = tool(KEYS["viewer"], "search_songs", {"search": "shut up"})
        self.assertFalse(result.get("isError"), result)
        found: dict = data(result)
        self.assertEqual(found["total"], 1)
        song: dict = found["songs"][0]
        # The other test may have edited it already, and then the placer has it
        self.assertIn(song["status"], ("READY", "PLACE_PENDING"))
        # Names next to the ids, whichever the other test left
        self.assertEqual(len(song["artists"]), 1)
        self.assertIn(song["artists"][0]["name"], ("Fun Guns", "WALK THE MOON"))
        self.assertEqual(song["album"]["name"], "Talking Is Hard")

    def test_viewer_cannot_edit(self) -> None:
        result: dict = tool(KEYS["viewer"], "update_songs", {"songs": [{"id": IDS["song"], "year": 2014}]})
        self.assertTrue(result.get("isError"), result)
        self.assertIn("library.manage", str(result["content"]))

    def test_editor_fixes_the_artist(self) -> None:
        arguments: dict = {"songs": [{"id": IDS["song"], "artists": [{"name": "WALK THE MOON"}], "year": 2014}]}
        result: dict = tool(KEYS["editor"], "update_songs", arguments)
        self.assertFalse(result.get("isError"), result)
        song: dict = data(tool(KEYS["viewer"], "get_songs", {"ids": [IDS["song"]]}))["songs"][0]
        self.assertEqual([artist["name"] for artist in song["artists"]], ["WALK THE MOON"])
        self.assertEqual(song["year"], 2014)
        self.assertIsNotNone(song["edited_at"])

    def test_invalid_data_is_a_tool_error(self) -> None:
        result: dict = tool(KEYS["editor"], "update_songs", {"songs": [{"id": IDS["song"], "artists": []}]})
        self.assertTrue(result.get("isError"), result)

    def test_search_artists_and_albums(self) -> None:
        result: dict = tool(KEYS["viewer"], "search_artists", {"search": "rename"})
        self.assertFalse(result.get("isError"), result)
        self.assertIn(IDS["rename"], [artist["id"] for artist in data(result)["artists"]])
        result = tool(KEYS["viewer"], "search_albums", {"search": "talking"})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(data(result)["albums"][0]["id"], IDS["album"])

    def test_editor_renames_an_artist(self) -> None:
        result: dict = tool(KEYS["editor"], "update_artists", {"artists": [{"id": IDS["rename"], "name": "Renamed"}]})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(data(result)["artists"][0]["name"], "Renamed")

    def test_viewer_cannot_rename_an_artist(self) -> None:
        result: dict = tool(KEYS["viewer"], "update_artists", {"artists": [{"id": IDS["rename"], "name": "Nope"}]})
        self.assertTrue(result.get("isError"), result)
        self.assertIn("library.manage", str(result["content"]))

    def test_editor_sets_the_album_year(self) -> None:
        result: dict = tool(KEYS["editor"], "update_albums", {"albums": [{"id": IDS["album"], "year": 2014}]})
        self.assertFalse(result.get("isError"), result)
        album: dict = data(result)["albums"][0]
        self.assertEqual(album["year"], 2014)
        self.assertEqual(album["name"], "Talking Is Hard")

    def test_null_album_name_is_a_tool_error(self) -> None:
        result: dict = tool(KEYS["editor"], "update_albums", {"albums": [{"id": IDS["album"], "name": None}]})
        self.assertTrue(result.get("isError"), result)

    def test_editor_merges_artists(self) -> None:
        result: dict = tool(KEYS["editor"], "merge_artists", {"into": IDS["into"], "ids": [IDS["duplicate"]]})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(data(result)["artist"]["id"], IDS["into"])
        found: list[dict] = data(tool(KEYS["viewer"], "search_artists", {"search": "keep"}))["artists"]
        self.assertEqual([artist["id"] for artist in found], [IDS["into"]])

    def test_create_with_a_bad_reference_is_a_tool_error(self) -> None:
        # Refused before MusicBrainz is asked
        result: dict = tool(KEYS["editor"], "create_artist", {"reference": "not a link"})
        self.assertTrue(result.get("isError"), result)
        self.assertIn("reference", str(result["content"]))
        result = tool(KEYS["editor"], "create_album", {"reference": "https://musicbrainz.org/artist/"
                                                                    "89ad4ac3-39f7-470e-963a-56509c546377"})
        self.assertTrue(result.get("isError"), result)
