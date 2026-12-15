import asyncio
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

# The database lives in a temporary folder. Set before ov_radio reads its settings, unless another test module did
# already: setUpModule points DATABASE_URL to this one while its tests run.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import Permission, User  # noqa: E402
from ov_radio.services.user_service import UserService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
KEYS_PATH = "/api/auth/me/api-keys"
_previous_database_url: str = ""
# The ids of the two users made in setUpModule
IDS: dict[str, int] = {}
# The app, loaded in setUpModule and not at import: app.py mounts the media folder of the storage of the first module
# that imports it, and test_covers must be that one, as it reads its covers from that folder
app: FastAPI | None = None


async def seed() -> dict[str, int]:
    # Two users of the front, through the same service the command line uses
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            owner: User = await UserService(session).create("owner", "owner-password-1", [Permission.LIBRARY_VIEW])
            other: User = await UserService(session).create("other", "other-password-1", [Permission.LIBRARY_VIEW])
            return {
                "owner": owner.id,
                "other": other.id,
            }
    finally:
        await engine.dispose()


async def call_app(method: str, path: str, body: dict | None = None,
                   query: dict[str, str] | None = None) -> httpx.Response:
    # Through the app, on its own engine: the event loop of each call is its own
    engine = create_database_engine(DATABASE_URL)
    state: dict = {
        "engine": engine,
        "events": EventHub(present_event),
        "workers": SimpleNamespace(place=None),
    }

    async def wrapped(scope, receive, send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(state)
        await app(scope, receive, send)

    try:
        transport = httpx.ASGITransport(app=wrapped)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, json=body, params=query)
    finally:
        await engine.dispose()


def web(method: str, path: str, body: dict | None = None) -> httpx.Response:
    return asyncio.run(call_app(method, path, body))


def ping(key: str) -> httpx.Response:
    # A Subsonic call made with the key given, as a player makes it
    query: dict[str, str] = {
        "v": "1.16.1",
        "c": "test",
        "f": "json",
        "apiKey": key,
    }
    return asyncio.run(call_app("GET", "/rest/ping", query=query))


def as_user(user_id: int) -> None:
    # The logged in user of the requests that follow: the session check is replaced, as the other tests do
    async def logged_in() -> User:
        return User(id=user_id, name="user", password="", permissions=[])

    app.dependency_overrides[current_user] = logged_in


def setUpModule() -> None:
    # The real migrations, then the two users, on this database only
    global _previous_database_url, IDS, app
    _previous_database_url = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    get_settings.cache_clear()
    from ov_radio.app import app as fastapi_app  # noqa: E402
    app = fastapi_app
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    IDS = asyncio.run(seed())


def tearDownModule() -> None:
    # The other test modules get their own database and settings back
    app.dependency_overrides.clear()
    os.environ["DATABASE_URL"] = _previous_database_url
    get_settings.cache_clear()
    _TEMP.cleanup()


class ApiKeysTest(unittest.TestCase):

    def create_key(self, user_id: int, name: str) -> tuple[int, str]:
        # A key made through the web API by the user given: its id and the key, which is only in this answer
        as_user(user_id)
        created: httpx.Response = web("POST", KEYS_PATH, {"name": name})
        self.assertEqual(created.status_code, 201, created.text)
        body: dict = created.json()
        return body["api_key"]["id"], body["key"]

    def test_create_answers_201_with_the_key_once(self) -> None:
        as_user(IDS["owner"])
        created: httpx.Response = web("POST", KEYS_PATH, {"name": "Symfonium"})
        self.assertEqual(created.status_code, 201, created.text)
        body: dict = created.json()
        self.assertEqual(body["api_key"]["name"], "Symfonium")
        self.assertTrue(body["key"])

    def test_list_gives_id_name_and_created_at_but_neither_key_nor_hash(self) -> None:
        key_id, key = self.create_key(IDS["owner"], "Music Assistant")
        listed: httpx.Response = web("GET", KEYS_PATH)
        self.assertEqual(listed.status_code, 200, listed.text)
        rows: list[dict] = []
        for row in listed.json():
            if row["id"] == key_id:
                rows.append(row)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"id", "name", "created_at"})
        self.assertEqual(rows[0]["name"], "Music Assistant")
        self.assertIsNotNone(rows[0]["created_at"])
        # The messages do not repeat the key or its hash: only that they are found
        self.assertFalse(key in listed.text, "the key is in the list")
        digest: str = hashlib.sha256(key.encode("utf-8")).hexdigest()
        self.assertFalse(digest in listed.text, "the hash of the key is in the list")

    def test_key_opens_ping_until_it_is_deleted(self) -> None:
        key_id, key = self.create_key(IDS["owner"], "Feishin")
        answer: dict = ping(key).json()["subsonic-response"]
        self.assertEqual(answer["status"], "ok")
        as_user(IDS["owner"])
        deleted: httpx.Response = web("DELETE", KEYS_PATH + "/" + str(key_id))
        self.assertEqual(deleted.status_code, 204, deleted.text)
        answer = ping(key).json()["subsonic-response"]
        self.assertEqual(answer["status"], "failed")
        self.assertEqual(answer["error"]["code"], 44)

    def test_another_user_neither_sees_nor_deletes_the_key(self) -> None:
        key_id, key = self.create_key(IDS["owner"], "Symfonium")
        as_user(IDS["other"])
        listed: httpx.Response = web("GET", KEYS_PATH)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertNotIn(key_id, [row["id"] for row in listed.json()])
        denied: httpx.Response = web("DELETE", KEYS_PATH + "/" + str(key_id))
        self.assertEqual(denied.status_code, 404, denied.text)
        # The key still opens the API after the other user's attempt
        self.assertEqual(ping(key).json()["subsonic-response"]["status"], "ok")
        as_user(IDS["owner"])
        still_listed: httpx.Response = web("GET", KEYS_PATH)
        self.assertIn(key_id, [row["id"] for row in still_listed.json()])

    def test_empty_name_is_422(self) -> None:
        as_user(IDS["owner"])
        response: httpx.Response = web("POST", KEYS_PATH, {"name": ""})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("name", response.json()["errors"])

    def test_without_a_session_it_is_401(self) -> None:
        # No override: the request has no session cookie, so nobody is logged in
        app.dependency_overrides.clear()
        self.assertEqual(web("GET", KEYS_PATH).status_code, 401)
        self.assertEqual(web("POST", KEYS_PATH, {"name": "Symfonium"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
