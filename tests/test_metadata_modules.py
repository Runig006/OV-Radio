import os
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest import mock

# Everything lives in a temporary folder: database and storage. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/metadata.db")
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
import ov_radio.modules.metadata.get_metadata_modules as metadata_lookup  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app_settings import get_app_settings  # noqa: E402
from ov_radio.clients.base import ServiceError  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.exceptions import FieldErrors  # noqa: E402
from ov_radio.modules import ModuleKind, Modules  # noqa: E402
from ov_radio.modules.metadata import (  # noqa: E402
    ENRICHMENT_ORDER_KEY,
    IDENTIFICATION_ORDER_KEY,
    Capability,
    MetadataModule,
    ModuleUnavailable,
)
from ov_radio.modules.metadata.acoustid import AcoustIdModule  # noqa: E402
from ov_radio.modules.metadata.get_metadata_modules import get_metadata_modules  # noqa: E402
from ov_radio.services.setting_service import SettingService  # noqa: E402

KEY_SETTING: str = "modules.acoustid.key"
# What the settings are at the start of each test, and when it ends
DEFAULT_VALUES: dict[str, Any] = {
    KEY_SETTING: "",
}
DEFAULT_NAMES: list[str] = ["acoustid", "musicbrainz", "wikidata", "deezer", "coverartarchive", "wikipedia"]


class EarlyModule(MetadataModule):
    NAME: ClassVar[str] = "early"
    CAPABILITIES: ClassVar[frozenset[Capability]] = frozenset({Capability.ENTITY})
    DEFAULT_POSITION: ClassVar[int] = 1


class LateModule(MetadataModule):
    NAME: ClassVar[str] = "late"
    CAPABILITIES: ClassVar[frozenset[Capability]] = frozenset({Capability.ENTITY, Capability.ARTWORK})
    DEFAULT_POSITION: ClassVar[int] = 2


class NewestModule(MetadataModule):
    # Added after the order was saved: the saved list does not name it
    NAME: ClassVar[str] = "newest"
    CAPABILITIES: ClassVar[frozenset[Capability]] = frozenset({Capability.ENTITY})
    DEFAULT_POSITION: ClassVar[int] = 3


class SwitchesFake:
    # Stands for the AppSettings that start_modules reads: the switches only
    def __init__(self, values: dict[str, bool]) -> None:
        self.values: dict[str, bool] = values

    def get(self, key: str) -> bool:
        return self.values[key]


def names_of(modules: list[MetadataModule]) -> list[str]:
    names: list[str] = []
    for module in modules:
        names.append(module.NAME)
    return names


class OrderTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.settings = get_app_settings()
        defaults: dict[str, Any] = {
            ENRICHMENT_ORDER_KEY: self.settings.definitions[ENRICHMENT_ORDER_KEY].default,
            IDENTIFICATION_ORDER_KEY: self.settings.definitions[IDENTIFICATION_ORDER_KEY].default,
        }
        self.addAsyncCleanup(self.settings.replace, defaults)

    def run_with(self, instances: list[MetadataModule]) -> None:
        # The modules that are running: only these are asked
        running = SimpleNamespace(get_modules_of_kind=lambda kind: instances)
        patcher = mock.patch.object(metadata_lookup, "get_modules", return_value=running)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_default_order_is_by_position_and_gives_the_priorities_of_always(self) -> None:
        self.assertEqual(self.settings.get(IDENTIFICATION_ORDER_KEY), DEFAULT_NAMES)
        self.assertEqual(self.settings.get(ENRICHMENT_ORDER_KEY), DEFAULT_NAMES)
        self.assertEqual(self.settings.definitions[ENRICHMENT_ORDER_KEY].choices, tuple(DEFAULT_NAMES))

    async def test_the_order_setting_decides_who_goes_first(self) -> None:
        self.run_with([EarlyModule(), LateModule()])
        self.assertEqual(names_of(get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)), ["early", "late"])
        await self.settings.replace({ENRICHMENT_ORDER_KEY: ["late", "early"]})
        self.assertEqual(names_of(get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)), ["late", "early"])

    async def test_each_order_is_its_own_setting(self) -> None:
        self.run_with([EarlyModule(), LateModule()])
        await self.settings.replace({ENRICHMENT_ORDER_KEY: ["late", "early"]})
        identification: list[MetadataModule] = get_metadata_modules(Capability.ENTITY, IDENTIFICATION_ORDER_KEY)
        self.assertEqual(names_of(identification), ["early", "late"])

    async def test_a_module_missing_from_the_saved_order_goes_after_the_listed_ones(self) -> None:
        self.run_with([NewestModule(), EarlyModule(), LateModule()])
        await self.settings.replace({ENRICHMENT_ORDER_KEY: ["late", "early"]})
        found: list[MetadataModule] = get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(found), ["late", "early", "newest"])

    async def test_a_name_that_is_not_running_is_skipped(self) -> None:
        self.run_with([EarlyModule(), LateModule()])
        await self.settings.replace({ENRICHMENT_ORDER_KEY: ["gone", "late", "early"]})
        self.assertEqual(names_of(get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)), ["late", "early"])

    async def test_only_the_modules_with_the_capability_are_given(self) -> None:
        self.run_with([EarlyModule(), LateModule()])
        self.assertEqual(names_of(get_metadata_modules(Capability.ARTWORK, ENRICHMENT_ORDER_KEY)), ["late"])
        self.assertEqual(get_metadata_modules(Capability.FINGERPRINT, ENRICHMENT_ORDER_KEY), [])


class OrderSettingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(os.environ["DATABASE_URL"])
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.drop_all)
            await connection.run_sync(SQLModel.metadata.create_all)
        defaults: dict[str, Any] = {
            ENRICHMENT_ORDER_KEY: DEFAULT_NAMES,
            IDENTIFICATION_ORDER_KEY: DEFAULT_NAMES,
        }
        await get_app_settings().replace(defaults)
        self.addAsyncCleanup(get_app_settings().replace, defaults)

    async def save_order(self, key: str, names: list[str]) -> set[str]:
        values: dict[str, Any] = {
            key: names,
        }
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            return await SettingService(session).save(values)

    async def test_the_order_setting_rejects_a_name_that_is_not_a_module(self) -> None:
        with self.assertRaises(FieldErrors) as raised:
            await self.save_order(ENRICHMENT_ORDER_KEY, ["musicbrainz", "nothing"])
        self.assertEqual(raised.exception.errors, {ENRICHMENT_ORDER_KEY: "invalid_choice"})
        self.assertEqual(get_app_settings().get(ENRICHMENT_ORDER_KEY), DEFAULT_NAMES)

    async def test_the_order_setting_takes_the_names_of_the_modules(self) -> None:
        changed: set[str] = await self.save_order(IDENTIFICATION_ORDER_KEY, ["musicbrainz", "acoustid"])
        self.assertEqual(changed, {IDENTIFICATION_ORDER_KEY})
        self.assertEqual(get_app_settings().get(IDENTIFICATION_ORDER_KEY), ["musicbrainz", "acoustid"])


class RealModulesTest(unittest.IsolatedAsyncioTestCase):
    async def start_real_modules(self, off: list[str]) -> Modules:
        # The metadata modules found in the folders, started except the ones named
        switches: dict[str, bool] = {}
        modules: Modules = Modules()
        for loaded in modules.get_loaded_modules():
            switches["modules.{}.enabled".format(loaded.name)] = loaded.kind == ModuleKind.METADATA and loaded.name not in off
        await modules.start_modules(SwitchesFake(switches))
        self.addAsyncCleanup(modules.stop_modules)
        patcher = mock.patch.object(metadata_lookup, "get_modules", return_value=modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        return modules

    async def test_the_default_order_asks_musicbrainz_before_wikidata_and_wikidata_before_deezer(self) -> None:
        await self.start_real_modules([])
        entity: list[MetadataModule] = get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(entity), ["musicbrainz", "wikidata"])
        artwork: list[MetadataModule] = get_metadata_modules(Capability.ARTWORK, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(artwork), ["wikidata", "deezer", "coverartarchive"])
        fingerprint: list[MetadataModule] = get_metadata_modules(Capability.FINGERPRINT, IDENTIFICATION_ORDER_KEY)
        self.assertEqual(names_of(fingerprint), ["acoustid"])
        recording: list[MetadataModule] = get_metadata_modules(Capability.RECORDING, IDENTIFICATION_ORDER_KEY)
        self.assertEqual(names_of(recording), ["musicbrainz"])
        description: list[MetadataModule] = get_metadata_modules(Capability.DESCRIPTION, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(description), ["wikipedia"])

    async def test_a_disabled_metadata_module_is_not_asked(self) -> None:
        await self.start_real_modules(["musicbrainz", "deezer"])
        entity: list[MetadataModule] = get_metadata_modules(Capability.ENTITY, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(entity), ["wikidata"])
        artwork: list[MetadataModule] = get_metadata_modules(Capability.ARTWORK, ENRICHMENT_ORDER_KEY)
        self.assertEqual(names_of(artwork), ["wikidata", "coverartarchive"])
        self.assertEqual(get_metadata_modules(Capability.RECORDING, IDENTIFICATION_ORDER_KEY), [])


class AcoustIdModuleTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await get_app_settings().replace(DEFAULT_VALUES)
        self.addAsyncCleanup(get_app_settings().replace, DEFAULT_VALUES)
        self.module = AcoustIdModule()
        await self.module.start_module()
        self.addAsyncCleanup(self.module.stop_module)

    def answer_with(self, response: httpx.Response) -> list[httpx.Request]:
        # The requests the module makes, which every get this response
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return response

        self.module.client.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        return requests

    async def test_without_a_key_it_is_unavailable_and_asks_nothing(self) -> None:
        requests: list[httpx.Request] = self.answer_with(httpx.Response(200, json={"status": "ok", "results": []}))
        with self.assertRaisesRegex(ModuleUnavailable, "no AcoustID key") as raised:
            await self.module.get_fingerprint_matches("FINGERPRINT", 200.0)
        self.assertIsNone(raised.exception.retry_after)
        self.assertIsInstance(raised.exception, ServiceError)
        self.assertEqual(requests, [])

    async def test_the_key_is_the_setting_and_a_change_applies_at_once(self) -> None:
        body: dict = {
            "status": "ok",
            "results": [{"score": 0.9, "recordings": [{"id": "r1", "title": "Song", "duration": 200}]}],
        }
        requests: list[httpx.Request] = self.answer_with(httpx.Response(200, json=body))
        await get_app_settings().replace({KEY_SETTING: "first"})
        matches = await self.module.get_fingerprint_matches("FINGERPRINT", 200.0)
        await get_app_settings().replace({KEY_SETTING: "second"})
        await self.module.get_fingerprint_matches("FINGERPRINT", 200.0)
        self.assertIn("client=first", requests[0].content.decode())
        self.assertIn("client=second", requests[1].content.decode())
        self.assertEqual(matches[0].score, 0.9)
        self.assertEqual(matches[0].recording_ids, ["r1"])
        self.assertEqual(matches[0].recordings[0]["title"], "Song")

    async def test_a_failure_of_the_service_is_unavailable_with_its_text(self) -> None:
        self.answer_with(httpx.Response(400, json={"status": "error"}))
        await get_app_settings().replace({KEY_SETTING: "key"})
        with self.assertRaisesRegex(ModuleUnavailable, "acoustid 400"):
            await self.module.get_fingerprint_matches("FINGERPRINT", 200.0)

    def test_the_key_is_a_secret_setting_empty_by_default(self) -> None:
        definition = get_app_settings().definitions[KEY_SETTING]
        self.assertTrue(definition.secret)
        self.assertEqual(definition.default, "")


if __name__ == "__main__":
    unittest.main()
