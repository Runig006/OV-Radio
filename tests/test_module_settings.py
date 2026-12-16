import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import ov_radio.models  # noqa: F401  (imports every model so the metadata is complete)
from ov_radio.config import get_settings
from ov_radio.database import get_session
from ov_radio.main import create_app
from ov_radio.models.base import Base
from ov_radio.models.setting import Setting
from ov_radio.modules.base.loader import get_module_registry
from ov_radio.modules.base.settings_definitions import get_setting_definitions
from ov_radio.modules.base.settings_store import read_module_settings, read_setting, seed_default_settings
from ov_radio.repositories.setting_repository import SettingRepository
from tests.auth_support import log_in_as_admin
from tests.module_samples import METADATA_CODE, METADATA_MANIFEST, DOWNLOADER_CODE, DOWNLOADER_MANIFEST, make_plugin

SCRATCH_DIR = Path(".openclaw/tmp/module-test")

# Settings of the demo module besides the timeout of the sample manifest
EXTRA_SETTINGS = """
[[settings]]
key = "api_key"
type = "string"
secret = true

[[settings]]
key = "tags"
type = "list"
default = ["a"]

[[settings]]
key = "loud"
type = "bool"
default = false

[[settings]]
key = "ratio"
type = "float"
default = 0.5
minimum = 0
maximum = 1
"""


class ScratchCase(unittest.IsolatedAsyncioTestCase):
    # A plugins folder with a demo downloader, a demo metadata module and a broken one, and a scratch SQLite database.
    # The settings, the registry and the definitions are cached by the app: they are rebuilt for this folder.

    async def asyncSetUp(self) -> None:
        # Scratch folder inside the project, removed after the engine is disposed
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        self.temp_dir = tempfile.TemporaryDirectory(dir=SCRATCH_DIR)
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)

        # Plugins
        plugins_dir = root / "plugins"
        plugins_dir.mkdir()
        make_plugin(plugins_dir, "demo", DOWNLOADER_MANIFEST.format(name="demo", extra="") + EXTRA_SETTINGS, DOWNLOADER_CODE)
        make_plugin(plugins_dir, "meta", METADATA_MANIFEST.format(name="meta"), METADATA_CODE)
        make_plugin(plugins_dir, "broken", "name = ", DOWNLOADER_CODE)
        environment = mock.patch.dict(os.environ, {"OV_RADIO_PLUGINS_DIR": str(plugins_dir)})
        environment.start()
        self.addCleanup(environment.stop)
        self.reset_caches()
        self.addCleanup(self.reset_caches)

        # Database
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{(root / 'settings.sqlite3').as_posix()}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)

    def reset_caches(self) -> None:
        get_settings.cache_clear()
        get_module_registry.cache_clear()
        get_setting_definitions.cache_clear()


class TestSettingStore(ScratchCase):
    async def test_defaults_are_inserted_once(self) -> None:
        async with self.session_factory() as session:
            created = await seed_default_settings(session)
            created_again = await seed_default_settings(session)
            rows = await SettingRepository(session).find_by_keys(list(get_setting_definitions().keys()))

        # metadata.order, downloader.concurrency, sync.check_minutes, audio.opus_bitrate, logs.level, logs.keep_days, auth.session_days, enabled of the two loaded modules, the timeout, tags, loud and ratio of demo
        values = {}
        for row in rows:
            values[row.key] = row.value
        self.assertEqual(created, 13)
        self.assertEqual(values["logs.level"], "INFO")
        self.assertEqual(values["logs.keep_days"], 14)
        self.assertEqual(values["downloader.concurrency"], 2)
        self.assertEqual(values["sync.check_minutes"], 5)
        self.assertEqual(values["audio.opus_bitrate"], "160k")
        self.assertEqual(created_again, 0)
        self.assertEqual(values["metadata.order"], [])
        self.assertIs(values["modules.demo.enabled"], True)
        self.assertEqual(values["modules.demo.timeout_seconds"], 60)
        self.assertEqual(values["modules.demo.tags"], ["a"])
        self.assertIs(values["modules.demo.loud"], False)

        # No default, no row; the broken module has no definitions at all
        self.assertNotIn("modules.demo.api_key", values)
        self.assertNotIn("modules.broken.enabled", values)

    async def test_existing_rows_are_never_overwritten(self) -> None:
        async with self.session_factory() as session:
            session.add(Setting(key="modules.demo.timeout_seconds", value=300))
            session.add(Setting(key="metadata.order", value=["meta", "demo"]))
            await session.commit()
            created = await seed_default_settings(session)
            timeout = await read_setting(session, "modules.demo.timeout_seconds")
            order = await read_setting(session, "metadata.order")

        self.assertEqual(created, 11)
        self.assertEqual(timeout, 300)
        self.assertEqual(order, ["meta", "demo"])

    async def test_read_setting_falls_back_to_the_default(self) -> None:
        async with self.session_factory() as session:
            self.assertEqual(await read_setting(session, "modules.demo.timeout_seconds"), 60)
            self.assertIs(await read_setting(session, "modules.meta.enabled"), True)
            self.assertIsNone(await read_setting(session, "modules.demo.api_key"))
            self.assertIsNone(await read_setting(session, "nothing.defined"))

    async def test_read_module_settings(self) -> None:
        async with self.session_factory() as session:
            session.add(Setting(key="modules.demo.api_key", value="secret-value"))
            session.add(Setting(key="modules.demo.timeout_seconds", value=120))
            session.add(Setting(key="modules.meta.something", value="not for demo"))
            await session.commit()
            demo_settings = await read_module_settings(session, "demo")
            meta_settings = await read_module_settings(session, "meta")

        # Prefix stripped, stored values over defaults, no default and no row is None, enabled is not a module setting
        self.assertEqual(
            demo_settings,
            {"timeout_seconds": 120, "api_key": "secret-value", "tags": ["a"], "loud": False, "ratio": 0.5},
        )
        self.assertEqual(meta_settings, {})

    async def test_read_module_settings_of_unknown_or_broken_module(self) -> None:
        async with self.session_factory() as session:
            with self.assertRaises(LookupError):
                await read_module_settings(session, "nope")
            with self.assertRaises(LookupError):
                await read_module_settings(session, "broken")


class HttpCase(ScratchCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()

        # The real app over the scratch database
        app = create_app()

        async def override_session():
            async with self.session_factory() as session:
                yield session

        app.dependency_overrides[get_session] = override_session
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        await log_in_as_admin(self.client, self.session_factory)

    async def save(self, items: list[dict]) -> httpx.Response:
        return await self.client.post("/settings/save", json=items)

    async def query(self, path: str, body: dict) -> httpx.Response:
        return await self.client.request("QUERY", path, json=body)


class TestSettingValidation(HttpCase):
    async def test_valid_values_are_saved(self) -> None:
        response = await self.save([
            {"key": "modules.demo.timeout_seconds", "value": 45},
            {"key": "modules.demo.loud", "value": True},
            {"key": "modules.demo.ratio", "value": 1},
            {"key": "modules.demo.tags", "value": ["x", "y"]},
            {"key": "metadata.order", "value": ["meta", "demo"]},
        ])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["value"], 45)

    async def check_rejected(self, items: list[dict], message_part: str) -> None:
        response = await self.save(items)
        self.assertEqual(response.status_code, 422)
        self.assertIn(message_part, response.json()["detail"])

    async def test_wrong_type(self) -> None:
        await self.check_rejected([{"key": "modules.demo.timeout_seconds", "value": "fast"}], "must be an integer")
        await self.check_rejected([{"key": "modules.demo.timeout_seconds", "value": True}], "must be an integer")
        await self.check_rejected([{"key": "modules.demo.timeout_seconds", "value": 1.5}], "must be an integer")
        await self.check_rejected([{"key": "modules.demo.loud", "value": 1}], "must be true or false")
        await self.check_rejected([{"key": "modules.demo.api_key", "value": 12}], "must be a string")
        await self.check_rejected([{"key": "modules.demo.tags", "value": "a"}], "must be a list")
        await self.check_rejected([{"key": "modules.demo.ratio", "value": "half"}], "must be a number")
        await self.check_rejected([{"key": "modules.demo.enabled", "value": "yes"}], "must be true or false")
        await self.check_rejected([{"key": "metadata.order", "value": "demo"}], "must be a list")

    async def test_range(self) -> None:
        await self.check_rejected([{"key": "modules.demo.timeout_seconds", "value": 9}], "at least 10")
        await self.check_rejected([{"key": "modules.demo.ratio", "value": 1.5}], "at most 1")

    async def test_nothing_is_saved_when_one_item_fails(self) -> None:
        await self.check_rejected(
            [{"key": "modules.demo.loud", "value": True}, {"key": "modules.demo.timeout_seconds", "value": 1}],
            "at least 10",
        )
        response = await self.query("/settings/scroll", {})
        self.assertEqual(response.json()["items"], [])

    async def test_value_without_default_can_be_emptied(self) -> None:
        response = await self.save([{"key": "modules.demo.api_key", "value": None}])
        self.assertEqual(response.status_code, 200)

    async def test_value_with_default_cannot_be_emptied(self) -> None:
        await self.check_rejected([{"key": "modules.demo.timeout_seconds", "value": None}], "cannot be empty")

    async def test_key_without_definition_passes(self) -> None:
        response = await self.save([{"key": "something.else", "value": {"any": ["thing"]}}])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["value"], {"any": ["thing"]})

    async def test_update_by_id_is_validated_with_the_key_of_the_row(self) -> None:
        created = await self.save([{"key": "modules.demo.timeout_seconds", "value": 45}])
        row_id = created.json()[0]["id"]

        await self.check_rejected([{"id": row_id, "value": 2}], "at least 10")
        response = await self.save([{"id": row_id, "value": 90}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["value"], 90)


class TestSecretMasking(HttpCase):
    async def test_secret_never_leaves_the_api(self) -> None:
        saved = await self.save([
            {"key": "modules.demo.api_key", "value": "very-secret"},
            {"key": "modules.demo.timeout_seconds", "value": 45},
            {"key": "modules.demo.tags", "value": []},
        ])

        # Save
        secret_row, plain_row, empty_list_row = saved.json()
        self.assertIsNone(secret_row["value"])
        self.assertIs(secret_row["is_set"], True)
        self.assertEqual(plain_row["value"], 45)
        self.assertIs(plain_row["is_set"], True)
        self.assertEqual(empty_list_row["value"], [])

        # Find
        found = await self.query("/settings/find", {"ids": [secret_row["id"], plain_row["id"]]})
        self.assertIsNone(found.json()[0]["value"])
        self.assertIs(found.json()[0]["is_set"], True)
        self.assertEqual(found.json()[1]["value"], 45)

        # Scroll
        scrolled = await self.query("/settings/scroll", {})
        for item in scrolled.json()["items"]:
            if item["key"] == "modules.demo.api_key":
                self.assertIsNone(item["value"])
                self.assertIs(item["is_set"], True)
        self.assertNotIn("very-secret", scrolled.text)
        self.assertNotIn("very-secret", found.text)
        self.assertNotIn("very-secret", saved.text)

        # The value is stored all the same
        async with self.session_factory() as session:
            self.assertEqual(await read_setting(session, "modules.demo.api_key"), "very-secret")

    async def test_secret_without_value_is_not_set(self) -> None:
        saved = await self.save([{"key": "modules.demo.api_key", "value": None}])

        self.assertIsNone(saved.json()[0]["value"])
        self.assertIs(saved.json()[0]["is_set"], False)

    async def test_update_of_a_secret_by_id_stays_masked(self) -> None:
        created = await self.save([{"key": "modules.demo.api_key", "value": "first"}])
        updated = await self.save([{"id": created.json()[0]["id"], "value": "second"}])

        self.assertIsNone(updated.json()[0]["value"])
        self.assertNotIn("second", updated.text)


class TestModuleEndpoints(HttpCase):
    async def test_list(self) -> None:
        async with self.session_factory() as session:
            await seed_default_settings(session)
        response = await self.query("/modules/list", {})
        self.assertEqual(response.status_code, 200)

        modules = {}
        for module in response.json():
            modules[module["name"]] = module
        self.assertEqual(sorted(modules.keys()), ["broken", "demo", "meta"])

        # A loaded downloader module
        demo = modules["demo"]
        self.assertNotIn("type", demo)
        self.assertNotIn("source_types", demo)
        self.assertEqual(demo["capabilities"], [{"kind": "downloader", "name": "demo"}])
        self.assertEqual(modules["meta"]["capabilities"], [{"kind": "metadata", "name": "demo"}])
        self.assertEqual(demo["version"], "1.0.0")
        self.assertEqual(demo["state"], "loaded")
        self.assertIsNone(demo["error"])
        self.assertIs(demo["enabled"], True)
        definitions = {}
        for definition in demo["settings"]:
            definitions[definition["key"]] = definition
        self.assertEqual(definitions["modules.demo.timeout_seconds"]["default"], 60)
        self.assertEqual(definitions["modules.demo.timeout_seconds"]["minimum"], 10)
        self.assertIs(definitions["modules.demo.api_key"]["secret"], True)
        self.assertIsNone(definitions["modules.demo.api_key"]["default"])

        # The broken one is listed with its error
        self.assertEqual(modules["broken"]["state"], "error")
        self.assertIn("invalid TOML", modules["broken"]["error"])
        self.assertEqual(modules["broken"]["capabilities"], [])
        self.assertEqual(modules["broken"]["settings"], [])

    async def test_secret_default_is_not_exposed(self) -> None:
        # A secret with a default must not show it either
        make_plugin(
            Path(os.environ["OV_RADIO_PLUGINS_DIR"]),
            "withsecret",
            METADATA_MANIFEST.format(name="withsecret") + '\n[[settings]]\nkey = "token"\ntype = "string"\nsecret = true\ndefault = "factory-token"\n',
            METADATA_CODE,
        )
        self.reset_caches()
        response = await self.query("/modules/list", {})

        self.assertNotIn("factory-token", response.text)

    async def test_disabled_module_is_listed_as_disabled(self) -> None:
        await self.save([{"key": "modules.meta.enabled", "value": False}])
        response = await self.query("/modules/list", {})

        for module in response.json():
            if module["name"] == "meta":
                self.assertIs(module["enabled"], False)

    async def test_core(self) -> None:
        response = await self.query("/modules/core", {})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["settings"][0]["key"], "metadata.order")
        self.assertEqual(response.json()["settings"][0]["default"], [])
        self.assertIn("settings.metadata.order.label", response.json()["translations"]["en"])
        self.assertIn("settings.metadata.order.label", response.json()["translations"]["es"])
        self.assertIn("modules.capability.downloader", response.json()["translations"]["en"])
        self.assertIn("modules.capability.metadata", response.json()["translations"]["es"])
        keys = []
        for definition in response.json()["settings"]:
            keys.append(definition["key"])
        self.assertIn("sync.check_minutes", keys)

    async def test_health_gets_the_settings_of_the_module(self) -> None:
        await self.save([{"key": "modules.demo.timeout_seconds", "value": 77}])
        response = await self.query("/modules/health", {"name": "demo"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "message": "77", "version": "1.2"})

    async def test_health_of_unknown_module(self) -> None:
        response = await self.query("/modules/health", {"name": "nope"})
        self.assertEqual(response.status_code, 404)

    async def test_health_of_module_that_is_not_loaded(self) -> None:
        response = await self.query("/modules/health", {"name": "broken"})
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()
