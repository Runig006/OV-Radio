import contextlib
import json
import os
import sqlite3
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

# The database lives in a temporary folder. Set before ov_radio reads its settings, unless another module did
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/secrets.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app_settings import AppSettings, get_app_settings  # noqa: E402
from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.api import settings_controller  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.settings import SettingDefinition, SettingType  # noqa: E402
from ov_radio.exceptions import FieldErrors  # noqa: E402
from ov_radio.models import Setting, User  # noqa: E402
from ov_radio.services.setting_service import SettingService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SECRET_KEY: str = "downloaders.yt_dlp.cookies"
PLAIN_KEY: str = "workers.downloads.parallel"
COOKIES: str = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret-cookie-value-1234"
SETTINGS_PATH: str = "/api/settings"
# What the settings of the tests are at the start and when each test ends
DEFAULT_VALUES: dict[str, Any] = {
    SECRET_KEY: "",
    PLAIN_KEY: 1,
}


@contextlib.contextmanager
def encryption_key(value: str) -> Iterator[None]:
    # ENCRYPTION_KEY of the process as given while the block runs; an empty one stands for no key
    environment: dict[str, str] = {
        "ENCRYPTION_KEY": value,
    }
    with mock.patch.dict(os.environ, environment):
        get_settings.cache_clear()
        try:
            yield
        finally:
            get_settings.cache_clear()


async def logged_in() -> User:
    return User(id=1, name="user", password="", permissions=[])


class SecretSettingsTest(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.key: str = Fernet.generate_key().decode("ascii")
        self.enterContext(encryption_key(self.key))
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.drop_all)
            await connection.run_sync(SQLModel.metadata.create_all)
        # The AppSettings are shared by every test module: they go back to their defaults
        await get_app_settings().replace(DEFAULT_VALUES)
        self.addAsyncCleanup(get_app_settings().replace, DEFAULT_VALUES)

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    async def save_values(self, values: dict[str, Any], events: Any = None) -> set[str]:
        async with self.session() as session:
            return await SettingService(session, events).save(values)

    async def save_one(self, key: str, value: Any, events: Any = None) -> set[str]:
        values: dict[str, Any] = {
            key: value,
        }
        return await self.save_values(values, events)

    @staticmethod
    def request_body(key: str, value: Any) -> dict:
        return {
            "values": {
                key: value,
            },
        }

    async def load_settings(self) -> None:
        async with self.session() as session:
            await SettingService(session).load()

    async def read_row(self, key: str) -> Setting | None:
        async with self.session() as session:
            return await session.get(Setting, key)

    async def call_api(self, method: str, body: dict | None = None) -> httpx.Response:
        # The settings router alone, as the logged in user, on the engine of the test
        api: FastAPI = FastAPI()
        api.include_router(settings_controller.router)
        api.dependency_overrides[current_user] = logged_in
        state: dict = {
            "engine": self.engine,
            "events": mock.AsyncMock(),
        }

        async def wrapped(scope, receive, send) -> None:
            if scope["type"] == "http":
                scope.setdefault("state", {}).update(state)
            await api(scope, receive, send)

        transport = httpx.ASGITransport(app=wrapped)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, SETTINGS_PATH, json=body)

    @staticmethod
    def find_resource(response: httpx.Response, key: str) -> dict:
        for resource in response.json():
            if resource["key"] == key:
                return resource
        raise AssertionError("The setting {} is not in the answer".format(key))

    async def test_the_row_holds_a_token_and_not_the_value(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        row: Setting | None = await self.read_row(SECRET_KEY)
        self.assertIsNotNone(row)
        self.assertIsInstance(row.value, str)
        self.assertNotEqual(row.value, COOKIES)
        self.assertNotIn("secret-cookie-value", row.value)
        self.assertEqual(Fernet(self.key).decrypt(row.value.encode("ascii")).decode("utf-8"), COOKIES)

    async def test_app_settings_holds_the_plain_value_after_save_and_after_load(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        self.assertEqual(get_app_settings().get(SECRET_KEY), COOKIES)
        await get_app_settings().replace(DEFAULT_VALUES)
        await self.load_settings()
        self.assertEqual(get_app_settings().get(SECRET_KEY), COOKIES)

    async def test_the_api_never_has_the_value(self) -> None:
        saved: httpx.Response = await self.call_api("PUT", self.request_body(SECRET_KEY, COOKIES))
        self.assertEqual(saved.status_code, 200, saved.text)
        listed: httpx.Response = await self.call_api("GET")
        self.assertEqual(listed.status_code, 200, listed.text)
        for response in (saved, listed):
            self.assertNotIn("secret-cookie-value", response.text)
            resource: dict = self.find_resource(response, SECRET_KEY)
            self.assertTrue(resource["secret"])
            self.assertTrue(resource["has_value"])
            self.assertIsNone(resource["value"])
            self.assertIsNone(resource["default"])

    async def test_the_api_says_there_is_no_value_when_there_is_none(self) -> None:
        listed: httpx.Response = await self.call_api("GET")
        resource: dict = self.find_resource(listed, SECRET_KEY)
        self.assertTrue(resource["secret"])
        self.assertFalse(resource["has_value"])
        self.assertIsNone(resource["value"])

    async def test_a_setting_that_is_not_secret_keeps_its_value_and_has_value(self) -> None:
        listed: httpx.Response = await self.call_api("GET")
        resource: dict = self.find_resource(listed, PLAIN_KEY)
        self.assertFalse(resource["secret"])
        self.assertTrue(resource["has_value"])
        self.assertEqual(resource["value"], 1)
        self.assertEqual(resource["default"], 1)

    async def test_a_secret_not_in_the_request_is_left_as_it_is(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        saved: httpx.Response = await self.call_api("PUT", self.request_body(PLAIN_KEY, 3))
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(self.find_resource(saved, SECRET_KEY)["has_value"])
        self.assertEqual(get_app_settings().get(SECRET_KEY), COOKIES)
        row: Setting | None = await self.read_row(SECRET_KEY)
        self.assertIsNotNone(row)

    async def test_the_event_carries_has_value_and_never_the_value(self) -> None:
        events: mock.AsyncMock = mock.AsyncMock()
        both: dict[str, Any] = {
            SECRET_KEY: COOKIES,
            PLAIN_KEY: 2,
        }
        await self.save_values(both, events)
        events.broadcast.assert_awaited_once_with("settings.updated", {
            PLAIN_KEY: 2,
            SECRET_KEY: {
                "has_value": True,
            },
        })
        cleared: mock.AsyncMock = mock.AsyncMock()
        await self.save_one(SECRET_KEY, "", cleared)
        cleared.broadcast.assert_awaited_once_with("settings.updated", {
            SECRET_KEY: {
                "has_value": False,
            },
        })

    async def test_the_empty_string_clears_the_secret_and_deletes_the_row(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        self.assertIsNotNone(await self.read_row(SECRET_KEY))
        changed: set[str] = await self.save_one(SECRET_KEY, "")
        self.assertEqual(changed, {SECRET_KEY})
        self.assertIsNone(await self.read_row(SECRET_KEY))
        self.assertEqual(get_app_settings().get(SECRET_KEY), "")

    async def test_load_without_the_key_and_with_a_stored_secret_raises(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        with encryption_key(""):
            with self.assertRaises(ValueError) as raised:
                await self.load_settings()
        self.assertIn(SECRET_KEY, str(raised.exception))
        self.assertIn("ENCRYPTION_KEY", str(raised.exception))

    async def test_load_with_a_wrong_key_raises_without_the_value(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        row: Setting | None = await self.read_row(SECRET_KEY)
        with encryption_key(Fernet.generate_key().decode("ascii")):
            with self.assertRaises(ValueError) as raised:
                await self.load_settings()
        message: str = str(raised.exception)
        self.assertIn(SECRET_KEY, message)
        self.assertIn("ENCRYPTION_KEY", message)
        self.assertNotIn("secret-cookie-value", message)
        self.assertNotIn(row.value, message)

    async def test_load_with_a_key_that_is_not_a_fernet_key_raises(self) -> None:
        await self.save_one(SECRET_KEY, COOKIES)
        with encryption_key("not-a-fernet-key"):
            with self.assertRaises(ValueError) as raised:
                await self.load_settings()
        self.assertIn(SECRET_KEY, str(raised.exception))
        self.assertIn("ENCRYPTION_KEY", str(raised.exception))

    async def test_save_a_secret_without_the_key_is_a_field_error(self) -> None:
        with encryption_key(""):
            with self.assertRaises(FieldErrors) as raised:
                await self.save_one(SECRET_KEY, COOKIES)
        self.assertEqual(raised.exception.errors[SECRET_KEY], "encryption_key_missing")
        self.assertIsNone(await self.read_row(SECRET_KEY))

    async def test_load_without_a_stored_secret_needs_no_key(self) -> None:
        await self.save_one(PLAIN_KEY, 4)
        await get_app_settings().replace(DEFAULT_VALUES)
        with encryption_key(""):
            await self.load_settings()
        self.assertEqual(get_app_settings().get(PLAIN_KEY), 4)

    async def test_a_secret_of_another_type_than_a_string_or_a_text_raises(self) -> None:
        definition: SettingDefinition = SettingDefinition("modules.fake.number", SettingType.INTEGER, 1, secret=True)
        fake_modules: mock.Mock = mock.Mock()
        fake_modules.get_setting_definitions.return_value = [definition]
        with mock.patch("ov_radio.app_settings.get_modules", return_value=fake_modules):
            with self.assertRaisesRegex(ValueError, "modules.fake.number"):
                AppSettings()

    async def test_a_secret_string_is_accepted(self) -> None:
        definition: SettingDefinition = SettingDefinition("modules.fake.token", SettingType.STRING, "", secret=True)
        fake_modules: mock.Mock = mock.Mock()
        fake_modules.get_setting_definitions.return_value = [definition]
        with mock.patch("ov_radio.app_settings.get_modules", return_value=fake_modules):
            self.assertTrue(AppSettings().definitions["modules.fake.token"].secret)


class EncryptedSecretsMigrationTest(unittest.TestCase):

    def setUp(self) -> None:
        self.key: str = Fernet.generate_key().decode("ascii")
        self.path: str = tempfile.mkdtemp(dir=_TEMP.name) + "/migration.db"
        self.url: str = "sqlite+aiosqlite:///" + self.path.replace("\\", "/")
        self.migrate("0016", "")

    def migrate(self, revision: str, key: str, downgrade: bool = False) -> None:
        # The real migrations on the database of the test, with ENCRYPTION_KEY as given
        config: Config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        environment: dict[str, str] = {
            "DATABASE_URL": self.url,
        }
        with mock.patch.dict(os.environ, environment):
            with encryption_key(key):
                if downgrade:
                    command.downgrade(config, revision)
                else:
                    command.upgrade(config, revision)

    def insert_row(self, value: str) -> None:
        connection: sqlite3.Connection = sqlite3.connect(self.path)
        try:
            connection.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (SECRET_KEY, json.dumps(value)))
            connection.commit()
        finally:
            connection.close()

    def read_value(self) -> Any:
        connection: sqlite3.Connection = sqlite3.connect(self.path)
        try:
            row = connection.execute("SELECT value FROM settings WHERE key = ?", (SECRET_KEY,)).fetchone()
        finally:
            connection.close()
        return json.loads(row[0])

    def test_no_secret_row_needs_no_key(self) -> None:
        self.migrate("0017", "")
        self.migrate("0016", "", downgrade=True)

    def test_upgrade_encrypts_the_stored_value_as_a_json_string(self) -> None:
        self.insert_row(COOKIES)
        self.migrate("0017", self.key)
        token: Any = self.read_value()
        self.assertIsInstance(token, str)
        self.assertNotIn("secret-cookie-value", token)
        self.assertEqual(Fernet(self.key).decrypt(token.encode("ascii")).decode("utf-8"), COOKIES)

    def test_upgrade_with_a_row_and_no_key_raises_and_leaves_the_row(self) -> None:
        self.insert_row(COOKIES)
        with self.assertRaisesRegex(ValueError, "ENCRYPTION_KEY"):
            self.migrate("0017", "")
        self.assertEqual(self.read_value(), COOKIES)

    def test_downgrade_decrypts_the_value_back(self) -> None:
        self.insert_row(COOKIES)
        self.migrate("0017", self.key)
        self.migrate("0016", self.key, downgrade=True)
        self.assertEqual(self.read_value(), COOKIES)

    def test_downgrade_with_the_wrong_key_raises_without_the_value(self) -> None:
        self.insert_row(COOKIES)
        self.migrate("0017", self.key)
        with self.assertRaises(ValueError) as raised:
            self.migrate("0016", Fernet.generate_key().decode("ascii"), downgrade=True)
        self.assertIn(SECRET_KEY, str(raised.exception))
        self.assertNotIn("secret-cookie-value", str(raised.exception))


def tearDownModule() -> None:
    _TEMP.cleanup()


if __name__ == "__main__":
    unittest.main()
