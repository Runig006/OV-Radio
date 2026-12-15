import importlib
import os
import pkgutil
import tempfile
import unittest
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest import mock

# The settings and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db")
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

from ov_radio.entities.settings import SettingDefinition, SettingType  # noqa: E402
from ov_radio.modules import LoadedModule, Module, ModuleKind, Modules  # noqa: E402

# What the fake modules did, in order: started and stopped
EVENTS: list[str] = []
SOURCE_PREFIX: str = "ov_radio.modules.source."


class GoodSource(Module):
    NAME: str = "good"
    KIND: ModuleKind = ModuleKind.SOURCE
    SETTINGS: tuple[SettingDefinition, ...] = (
        SettingDefinition("modules.good.volume", SettingType.INTEGER, 5, 0, 10),
    )

    async def start_module(self) -> None:
        EVENTS.append("good started")

    async def stop_module(self) -> None:
        EVENTS.append("good stopped")


class OtherSource(Module):
    NAME: str = "other"
    KIND: ModuleKind = ModuleKind.SOURCE

    async def start_module(self) -> None:
        EVENTS.append("other started")

    async def stop_module(self) -> None:
        EVENTS.append("other stopped")


class SwitchedOffSource(Module):
    NAME: str = "off"
    KIND: ModuleKind = ModuleKind.SOURCE
    ENABLED_BY_DEFAULT: bool = False

    async def start_module(self) -> None:
        EVENTS.append("off started")


class FailingStartSource(Module):
    NAME: str = "boom"
    KIND: ModuleKind = ModuleKind.SOURCE

    async def start_module(self) -> None:
        raise RuntimeError("no port")


class WrongKindSource(Module):
    # Filed under source, but says it is metadata
    NAME: str = "wrongkind"
    KIND: ModuleKind = ModuleKind.METADATA


# The packages of the source folder, by name: a class is the MODULE it exports, an exception is raised on import,
# None is a package that exports nothing
FAKE_PACKAGES: dict[str, Any] = {
    "good": GoodSource,
    "other": OtherSource,
    "off": SwitchedOffSource,
    "boom": FailingStartSource,
    "wrongkind": WrongKindSource,
    "unimportable": ValueError("bad syntax"),
    "nomodule": None,
}


def fake_import_module(name: str) -> ModuleType:
    found: Any = FAKE_PACKAGES[name.removeprefix(SOURCE_PREFIX)]
    if isinstance(found, Exception):
        raise found
    package: ModuleType = ModuleType(name)
    if found is not None:
        package.MODULE = found
    return package


def modules_with(names: list[str]) -> Modules:
    # Modules discovered among fake packages of the source folder named; the other folders are not there
    infos: list[pkgutil.ModuleInfo] = []
    for name in names:
        infos.append(pkgutil.ModuleInfo(None, name, True))
    def fake_iter_modules(folders: list[str]) -> list[pkgutil.ModuleInfo]:
        # Only the source folder has packages
        if folders[0].endswith("source"):
            return infos
        return []

    with mock.patch.object(pkgutil, "iter_modules", side_effect=fake_iter_modules):
        with mock.patch.object(importlib, "import_module", side_effect=fake_import_module):
            return Modules()


class SwitchesFake:
    # Stands for the AppSettings that start_modules reads: the switches only
    def __init__(self, values: dict[str, bool]) -> None:
        self.values: dict[str, bool] = values

    def get(self, key: str) -> bool:
        return self.values[key]


class ModulesLoadTest(unittest.TestCase):

    def test_discovery_finds_youtube_as_a_source(self) -> None:
        modules: Modules = Modules()
        for loaded in modules.get_loaded_modules():
            if loaded.name == "youtube":
                self.assertIsNone(loaded.error)
                self.assertEqual(loaded.kind, ModuleKind.SOURCE)
                self.assertEqual(loaded.module_class.NAME, "youtube")
                return
        self.fail("youtube was not found among the modules")

    def test_a_module_of_another_kind_than_its_folder_is_failed_and_the_rest_load(self) -> None:
        modules: Modules = modules_with(["wrongkind", "good"])
        loaded: dict[str, LoadedModule] = {}
        for item in modules.get_loaded_modules():
            loaded[item.name] = item
        self.assertIn("KIND is metadata, the folder is source", loaded["wrongkind"].error)
        self.assertIsNone(loaded["good"].error)

    def test_an_import_that_raises_is_failed_with_its_type_and_text(self) -> None:
        modules: Modules = modules_with(["unimportable", "good"])
        loaded: dict[str, LoadedModule] = {}
        for item in modules.get_loaded_modules():
            loaded[item.name] = item
        self.assertIsNone(loaded["unimportable"].module_class)
        self.assertEqual(loaded["unimportable"].error, "Cannot import: ValueError: bad syntax")
        self.assertIsNone(loaded["good"].error)

    def test_a_package_without_module_is_failed(self) -> None:
        modules: Modules = modules_with(["nomodule"])
        loaded: Any = modules.get_loaded_modules()[0]
        self.assertIsNone(loaded.module_class)
        self.assertIn("MODULE", loaded.error)

    def test_each_module_has_its_switch_hidden_then_its_settings(self) -> None:
        modules: Modules = modules_with(["good"])
        definitions: list[SettingDefinition] = modules.get_setting_definitions()
        keys: list[str] = []
        for definition in definitions:
            keys.append(definition.key)
        self.assertEqual(keys, ["modules.good.enabled", "modules.good.volume"])
        self.assertTrue(definitions[0].hidden)
        self.assertTrue(definitions[0].default)


class ModulesStartTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        EVENTS.clear()

    async def test_a_disabled_module_is_not_started(self) -> None:
        modules: Modules = modules_with(["good", "off"])
        switches: SwitchesFake = SwitchesFake({
            "modules.good.enabled": True,
            "modules.off.enabled": False,
        })
        await modules.start_modules(switches)
        self.assertEqual(EVENTS, ["good started"])
        instances: list[Module] = modules.get_modules_of_kind(ModuleKind.SOURCE)
        self.assertEqual(len(instances), 1)
        self.assertIsInstance(instances[0], GoodSource)

    async def test_a_module_that_fails_to_start_is_failed_and_the_rest_start(self) -> None:
        modules: Modules = modules_with(["boom", "good"])
        switches: SwitchesFake = SwitchesFake({
            "modules.boom.enabled": True,
            "modules.good.enabled": True,
        })
        await modules.start_modules(switches)
        loaded: dict[str, LoadedModule] = {}
        for item in modules.get_loaded_modules():
            loaded[item.name] = item
        self.assertIsNone(loaded["boom"].instance)
        self.assertEqual(loaded["boom"].error, "Cannot start: RuntimeError: no port")
        self.assertEqual(EVENTS, ["good started"])
        self.assertEqual(len(modules.get_modules_of_kind(ModuleKind.SOURCE)), 1)

    async def test_stop_runs_in_reverse_order_of_the_start(self) -> None:
        modules: Modules = modules_with(["good", "other"])
        switches: SwitchesFake = SwitchesFake({
            "modules.good.enabled": True,
            "modules.other.enabled": True,
        })
        await modules.start_modules(switches)
        await modules.stop_modules()
        self.assertEqual(EVENTS, ["good started", "other started", "other stopped", "good stopped"])
        self.assertEqual(modules.get_modules_of_kind(ModuleKind.SOURCE), [])


if __name__ == "__main__":
    unittest.main()
