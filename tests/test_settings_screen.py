import os
import tempfile
import unittest
from typing import Any
from unittest import mock

# The database lives in a temporary folder. Set before ov_radio reads its settings, unless another module did
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/screen.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402

from ov_radio.app_settings import AppSettings, get_app_settings  # noqa: E402
from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.api import module_controller, settings_controller  # noqa: E402
from ov_radio.controllers.resources import ModuleResource  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.settings import SettingDefinition  # noqa: E402
from ov_radio.exceptions import FieldErrors  # noqa: E402
from ov_radio.models import Setting, User  # noqa: E402
from ov_radio.modules import LoadedModule, ModuleKind, get_modules  # noqa: E402
from ov_radio.workers import PIPELINE_WORKER_CLASSES, get_pause_setting_definitions  # noqa: E402

SETTINGS_PATH: str = "/api/settings"
MODULES_PATH: str = "/api/modules"
YOUTUBE_SWITCH: str = "modules.youtube.enabled"
ACOUSTID_KEY: str = "modules.acoustid.key"
# What the settings of the tests are when each test ends
DEFAULT_VALUES: dict[str, Any] = {
    YOUTUBE_SWITCH: True,
}


async def logged_in() -> User:
    return User(id=1, name="user", password="", permissions=[])


class SettingsScreenTest(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.drop_all)
            await connection.run_sync(SQLModel.metadata.create_all)
        # The AppSettings are shared by every test module: they go back to their defaults
        await get_app_settings().replace(DEFAULT_VALUES)
        self.addAsyncCleanup(get_app_settings().replace, DEFAULT_VALUES)

    async def call_api(self, method: str, path: str, body: dict | None = None) -> httpx.Response:
        # The settings and modules routers, as the logged in user, on the engine of the test
        api: FastAPI = FastAPI()
        api.include_router(settings_controller.router)
        api.include_router(module_controller.router)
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
            return await client.request(method, path, json=body)

    async def list_settings(self) -> dict[str, dict]:
        response: httpx.Response = await self.call_api("GET", SETTINGS_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        found: dict[str, dict] = {}
        for resource in response.json():
            found[resource["key"]] = resource
        return found

    async def list_modules(self) -> dict[str, dict]:
        response: httpx.Response = await self.call_api("GET", MODULES_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        found: dict[str, dict] = {}
        for resource in response.json():
            found[resource["name"]] = resource
        return found

    async def read_row(self, key: str) -> Setting | None:
        async with self.engine.connect() as connection:
            rows = await connection.execute(Setting.__table__.select().where(Setting.__table__.c.key == key))
            return rows.first()

    async def test_a_module_setting_carries_its_owner_and_the_core_has_none(self) -> None:
        found: dict[str, dict] = await self.list_settings()
        self.assertEqual(found["downloaders.youtube.min_duration"]["module"], "youtube")
        self.assertEqual(found["downloaders.pot.url"]["module"], "youtube")
        self.assertEqual(found[ACOUSTID_KEY]["module"], "acoustid")
        self.assertIsNone(found["system.language"]["module"])
        self.assertIsNone(found["workers.downloads.parallel"]["module"])
        self.assertIsNone(found["metadata.identification.order"]["module"])

    async def test_the_screen_hints_of_the_settings_are_in_the_resource(self) -> None:
        found: dict[str, dict] = await self.list_settings()
        minimum: dict = found["downloaders.youtube.min_duration"]
        self.assertEqual(minimum["section"], "downloads")
        self.assertEqual(minimum["sheet"], "youtube")
        self.assertEqual(minimum["icon"], "note")
        self.assertEqual(minimum["pair_key"], "downloaders.youtube.max_duration")
        self.assertEqual(minimum["pair_name"], "duration")
        self.assertEqual(minimum["unit"], "seconds")
        self.assertEqual(minimum["step"], 1)
        maximum: dict = found["downloaders.youtube.max_duration"]
        self.assertIsNone(maximum["pair_key"])
        self.assertEqual(maximum["step"], 60)
        url: dict = found["downloaders.pot.url"]
        self.assertEqual(url["sheet"], "pot")
        self.assertEqual(url["visible_when_key"], "downloaders.pot.local")
        self.assertEqual(url["visible_when_value"], False)
        self.assertEqual(found["logs.retention.days"]["unit"], "days")
        self.assertEqual(found["downloaders.yt_dlp.update_hours"]["unit"], "hours")
        self.assertEqual(found["checker.tags.max_genres"]["sheet"], "tags")
        self.assertFalse(found["system.language"]["ordering"])

    async def test_a_setting_a_module_draws_under_its_switch_has_no_sheet(self) -> None:
        found: dict[str, dict] = await self.list_settings()
        key: dict = found[ACOUSTID_KEY]
        self.assertIsNone(key["section"])
        self.assertIsNone(key["sheet"])
        self.assertIsNone(key["icon"])

    async def test_the_two_orders_are_lists_of_modules_that_only_change_order(self) -> None:
        found: dict[str, dict] = await self.list_settings()
        for key in ("metadata.identification.order", "metadata.enrichment.order"):
            self.assertTrue(found[key]["ordering"])
            self.assertEqual(found[key]["section"], "modules")
            self.assertEqual(found[key]["sheet"], "metadata")
            self.assertEqual(sorted(found[key]["value"]), sorted(found[key]["choices"]))

    async def test_the_list_follows_the_screen_sheet_by_sheet(self) -> None:
        response: httpx.Response = await self.call_api("GET", SETTINGS_PATH)
        sheets: list[str] = []
        keys: list[str] = []
        for resource in response.json():
            keys.append(resource["key"])
            if resource["sheet"] is not None and (not sheets or sheets[-1] != resource["sheet"]):
                sheets.append(resource["sheet"])
        self.assertEqual(sheets, ["general", "youtube", "pot", "yt_dlp", "match", "release", "tags", "metadata"])
        # Inside a sheet the settings of the module come before the ones of the core
        self.assertLess(keys.index("downloaders.youtube.pause_max"), keys.index("workers.downloads.parallel"))
        self.assertLess(keys.index("checker.tags.max_genres"), keys.index("workers.tags.batch_size"))
        # A setting without a sheet goes after the ones with one
        self.assertGreater(keys.index(ACOUSTID_KEY), keys.index("metadata.enrichment.order"))

    async def test_the_switches_and_the_pauses_are_not_in_the_list(self) -> None:
        found: dict[str, dict] = await self.list_settings()
        self.assertNotIn(YOUTUBE_SWITCH, found)
        self.assertNotIn("workers.sync.paused", found)

    async def test_the_modules_say_their_saved_switch(self) -> None:
        found: dict[str, dict] = await self.list_modules()
        self.assertIs(found["youtube"]["enabled"], True)
        # Nobody started the modules in this test: the switch is on and the state is not running
        self.assertEqual(found["youtube"]["state"], "disabled")
        self.assertEqual(found["youtube"]["kind"], "source")

    async def test_a_module_that_did_not_load_has_no_switch(self) -> None:
        loaded: LoadedModule = LoadedModule(
            name="broken", kind=ModuleKind.SOURCE, module_class=None, error="Cannot import: ValueError: bad",
        )
        resource: ModuleResource = module_controller.get_resource(loaded, get_app_settings())
        self.assertIsNone(resource.enabled)
        self.assertEqual(resource.state, "failed")
        self.assertEqual(resource.error, "Cannot import: ValueError: bad")

    async def test_put_saves_the_switch_of_the_module(self) -> None:
        response: httpx.Response = await self.call_api("PUT", MODULES_PATH + "/youtube", {"enabled": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIs(response.json()["enabled"], False)
        self.assertIs(get_app_settings().get(YOUTUBE_SWITCH), False)
        self.assertIsNotNone(await self.read_row(YOUTUBE_SWITCH))
        listed: dict[str, dict] = await self.list_modules()
        self.assertIs(listed["youtube"]["enabled"], False)

    async def test_put_back_to_the_default_removes_the_row(self) -> None:
        await self.call_api("PUT", MODULES_PATH + "/youtube", {"enabled": False})
        response: httpx.Response = await self.call_api("PUT", MODULES_PATH + "/youtube", {"enabled": True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIs(response.json()["enabled"], True)
        self.assertIsNone(await self.read_row(YOUTUBE_SWITCH))

    async def test_put_does_not_start_or_stop_the_module(self) -> None:
        loaded: LoadedModule = get_modules().get_loaded_modules()[0]
        instance_before: Any = loaded.instance
        await self.call_api("PUT", MODULES_PATH + "/" + loaded.name, {"enabled": False})
        self.assertIs(loaded.instance, instance_before)

    async def test_put_rejects_an_unknown_module(self) -> None:
        response: httpx.Response = await self.call_api("PUT", MODULES_PATH + "/nothing", {"enabled": False})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertIsNone(await self.read_row("modules.nothing.enabled"))

    async def test_put_rejects_a_switch_that_is_not_a_boolean(self) -> None:
        response: httpx.Response = await self.call_api("PUT", MODULES_PATH + "/youtube", {"enabled": "maybe"})
        self.assertEqual(response.status_code, 422, response.text)

    async def test_the_settings_endpoint_does_not_take_a_switch(self) -> None:
        body: dict = {
            "values": {
                YOUTUBE_SWITCH: False,
            },
        }
        # The app turns the error into a 422 with its handler; here the router is bare
        with self.assertRaises(FieldErrors) as raised:
            await self.call_api("PUT", SETTINGS_PATH, body)
        self.assertEqual(raised.exception.errors, {YOUTUBE_SWITCH: "unknown"})
        self.assertIs(get_app_settings().get(YOUTUBE_SWITCH), True)


class WorkerPauseSettingsTest(unittest.TestCase):

    def test_there_is_one_pause_setting_per_worker_class_named_after_it(self) -> None:
        names: list[str] = []
        for worker_class in PIPELINE_WORKER_CLASSES:
            names.append("workers.{}.paused".format(worker_class.NAME))
        keys: list[str] = []
        for definition in get_pause_setting_definitions():
            keys.append(definition.key)
        self.assertEqual(keys, names)
        self.assertEqual(
            keys,
            [
                "workers.sync.paused",
                "workers.additions.paused",
                "workers.downloads.paused",
                "workers.tags.paused",
                "workers.place.paused",
                "workers.loudness.paused",
            ],
        )

    def test_a_pause_setting_is_a_hidden_switch_that_starts_off(self) -> None:
        for definition in get_pause_setting_definitions():
            self.assertTrue(definition.hidden)
            self.assertIs(definition.default, False)
            self.assertIsNone(definition.module)

    def test_app_settings_takes_them_once(self) -> None:
        app_settings: AppSettings = AppSettings()
        definitions: list[SettingDefinition] = get_pause_setting_definitions()
        self.assertNotIn("workers.sync.paused", app_settings.definitions)
        app_settings.add_definitions(definitions)
        for definition in definitions:
            self.assertIs(app_settings.get(definition.key), False)
        with self.assertRaises(ValueError):
            app_settings.add_definitions(definitions)


if __name__ == "__main__":
    unittest.main()
