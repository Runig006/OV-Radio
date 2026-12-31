from ov_radio.testing.test_environment import TEMP_DIR

import json
import shutil
import unittest
from pathlib import Path

from ov_radio.database.sessions import session_factory
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import FRONT_TEXT_GROUPS, get_module_registry
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.testing.database_test_case import DatabaseTestCase

# Fake modules written as folders, loaded by the registry as it loads the ones of modules/
MODULES_DIR = TEMP_DIR / "registry-modules"

REPO_DIR = Path(__file__).resolve().parents[1]
FRONT_LOCALES_ES_DIR = REPO_DIR / "frontend" / "src" / "locales" / "es"
DMSC_LOCALES_ES_DIR = REPO_DIR / "frontend" / "src" / "dmsc" / "locales" / "es"

DOWNLOADER_CODE = """from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module

from .helpers.texts import LABEL


class FakeDownloader(Module):
    events = []

    async def register_module_settings(self, setting_service):
        await setting_service.register(self.name + ".label", "string", LABEL, {})

    async def start_module(self, context):
        self.events.append("start " + self.name)

    async def stop_module(self):
        self.events.append("stop " + self.name)

    def list_resources_forms(self):
        fields = [{"key": "url", "type": "string"}]
        return [{"type": "fake.example", "fields": fields}, {"type": "shared.example", "fields": fields}]

    def check_ref(self, source_type, ref):
        if "url" not in ref:
            raise InvalidRefError("No url")

    async def download_source(self, source, origin, context, hint):
        return False
"""

META_CODE = """from ov_radio.modules.module import Module


class FakeMeta(Module):
    async def register_module_settings(self, setting_service):
        raise RuntimeError("Settings are broken")

    async def start_module(self, context):
        raise RuntimeError("Port in use")

    async def process_songs(self, song_ids, call):
        return {}
"""

SHARED_CODE = """from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module


class FakeShared(Module):
    def list_resources_forms(self):
        return [{"type": "shared.example", "fields": [{"key": "link", "type": "string"}]}]

    def check_ref(self, source_type, ref):
        if "link" not in ref:
            raise InvalidRefError("No link")

    async def download_source(self, source, origin, context, hint):
        return False
"""

NOT_A_MODULE_CODE = """class NotAModule:
    pass
"""

BROKEN_IMPORT_CODE = """import a_package_that_is_not_there
"""


def write_module(name: str, manifest: str, files: dict[str, str]) -> None:
    folder = MODULES_DIR / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("", encoding="utf-8")
    (folder / "manifest.toml").write_text(manifest, encoding="utf-8")
    for relative, code in files.items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")


def write_modules() -> None:
    shutil.rmtree(MODULES_DIR, ignore_errors=True)
    write_module("regdownloader", 'name = "regdownloader"\nversion = "2.1.0"\nentry = "fake_downloader:FakeDownloader"\npriority = 20\n', {
        "fake_downloader.py": DOWNLOADER_CODE,
        "helpers/__init__.py": "",
        "helpers/texts.py": 'LABEL = "From a subpackage"\n',
        "locales/es.json": json.dumps({"module_name": "Descargador de prueba"}),
        "locales/en.json": json.dumps({"module_name": "Test downloader"}),
    })
    write_module("regmeta", 'name = "regmeta"\nversion = "1.0.0"\nentry = "fake_meta:FakeMeta"\npriority = 10\n', {
        "fake_meta.py": META_CODE,
    })
    write_module("regshared", 'name = "regshared"\nversion = "1.0.0"\nentry = "fake_shared:FakeShared"\npriority = 30\n', {
        "fake_shared.py": SHARED_CODE,
    })
    write_module("regnoentry", 'name = "regnoentry"\nversion = "1.0.0"\n', {})
    # A module cannot be named as a group of texts of the front
    write_module("regapp", 'name = "app"\nversion = "1.0.0"\nentry = "fake_app:FakeApp"\n', {})
    write_module("regnotmodule", 'name = "regnotmodule"\nversion = "1.0.0"\nentry = "not_module:NotAModule"\n', {
        "not_module.py": NOT_A_MODULE_CODE,
    })
    write_module("regbroken", 'name = "regbroken"\nversion = "1.0.0"\nentry = "broken:Broken"\n', {
        "broken.py": BROKEN_IMPORT_CODE,
    })
    # A folder without a manifest is not a module
    (MODULES_DIR / "notes").mkdir()


class TestModuleRegistry(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        write_modules()
        self.registry = get_module_registry()
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.registry.load_modules(MODULES_DIR)
        self.downloader = self.registry.modules_by_name["regdownloader"].instance
        self.downloader.events.clear()

    def test_a_good_module_is_loaded_with_its_manifest(self) -> None:
        loaded = self.registry.modules_by_name["regdownloader"]
        self.assertEqual(loaded.state, "loaded")
        self.assertIsNone(loaded.error)
        self.assertEqual(loaded.version, "2.1.0")
        self.assertEqual(loaded.priority, 20)
        self.assertEqual(loaded.instance.name, "regdownloader")
        self.assertEqual(loaded.instance.version, "2.1.0")

    def test_a_folder_without_manifest_is_not_listed(self) -> None:
        self.assertNotIn("notes", self.registry.modules_by_name)

    def test_a_module_that_cannot_load_stays_listed_with_its_error(self) -> None:
        errors = {}
        for name in ("regnoentry", "regnotmodule", "regbroken"):
            loaded = self.registry.modules_by_name[name]
            self.assertEqual(loaded.state, "error")
            self.assertIsNone(loaded.instance)
            errors[name] = loaded.error
        self.assertEqual(errors["regnoentry"], "manifest.toml of regnoentry has no entry")
        self.assertEqual(errors["regnotmodule"], "not_module:NotAModule is not a subclass of Module")
        self.assertIn("a_package_that_is_not_there", errors["regbroken"])

    def test_a_module_named_as_a_group_of_texts_of_the_front_stays_listed_with_its_error(self) -> None:
        loaded = self.registry.modules_by_name["regapp"]
        self.assertEqual(loaded.state, "error")
        self.assertIsNone(loaded.instance)
        self.assertEqual(loaded.error, "The module name app is a group of texts of the front")

    def test_modules_are_listed_by_priority_then_name(self) -> None:
        names = []
        for loaded in self.registry.list_loaded_modules():
            names.append(loaded.name)
        self.assertEqual(names, [
            "regmeta",
            "regdownloader",
            "regshared",
            "regapp",
            "regbroken",
            "regnoentry",
            "regnotmodule",
        ])

    def test_the_texts_of_every_module_go_under_its_name(self) -> None:
        texts = self.registry.build_texts_by_locale()
        self.assertEqual(texts["es"]["regdownloader"], {"module_name": "Descargador de prueba"})
        self.assertEqual(texts["en"]["regdownloader"], {"module_name": "Test downloader"})

    def test_the_names_of_the_front_texts_are_the_groups_of_texts_of_the_front(self) -> None:
        names = set()
        for folder in (FRONT_LOCALES_ES_DIR, DMSC_LOCALES_ES_DIR):
            for path in folder.glob("*.json"):
                names.add(path.stem)
        self.assertEqual(names, set(FRONT_TEXT_GROUPS))

    def test_the_capabilities_come_from_what_the_class_overrides(self) -> None:
        downloads = []
        for module in self.registry.get_modules_with(ModuleCapability.DOWNLOAD_SOURCE):
            downloads.append(module.name)
        metas = []
        for module in self.registry.get_modules_with(ModuleCapability.ADD_META):
            metas.append(module.name)
        self.assertEqual(downloads, ["regdownloader", "regshared"])
        self.assertEqual(metas, ["regmeta"])

    def test_a_type_with_different_forms_is_listed_once_for_each_form(self) -> None:
        url_fields = [{"key": "url", "type": "string"}]
        forms = [
            {
                "type": "fake.example",
                "modules": ["regdownloader"],
                "fields": url_fields,
            },
            {
                "type": "shared.example",
                "modules": ["regdownloader"],
                "fields": url_fields,
            },
            {
                "type": "shared.example",
                "modules": ["regshared"],
                "fields": [{"key": "link", "type": "string"}],
            },
        ]
        self.assertEqual(self.registry.list_download_forms(), forms)

    def test_the_same_form_of_two_modules_is_listed_once_with_both(self) -> None:
        self.add_module("regtwin", type(self.downloader)(), priority=5)

        listed = []
        for form in self.registry.list_download_forms():
            listed.append((form["type"], form["modules"]))

        self.assertEqual(listed, [
            ("fake.example", ["regtwin", "regdownloader"]),
            ("shared.example", ["regtwin", "regdownloader"]),
            ("shared.example", ["regshared"]),
        ])

    def test_the_modules_of_a_type_are_every_one_with_a_form_of_it(self) -> None:
        names = []
        for module in self.registry.list_source_modules("shared.example"):
            names.append(module.name)
        self.assertEqual(names, ["regdownloader", "regshared"])
        self.assertEqual(self.registry.list_source_modules("nope.example"), [])

    def test_a_ref_is_good_when_any_module_of_its_type_takes_it(self) -> None:
        self.registry.check_source_ref("shared.example", {"url": "x"})
        self.registry.check_source_ref("shared.example", {"link": "x"})
        self.assertTrue(self.registry.has_source_module("shared.example", {"link": "x"}))
        self.assertFalse(self.registry.has_source_module("fake.example", {"link": "x"}))
        self.assertFalse(self.registry.has_source_module("nope.example", {"link": "x"}))

    def test_a_ref_nobody_takes_says_why_of_each_module(self) -> None:
        with self.assertRaisesRegex(InvalidRefError, "^No url$"):
            self.registry.check_source_ref("fake.example", {})
        with self.assertRaisesRegex(InvalidRefError, "^regdownloader: No url; regshared: No link$"):
            self.registry.check_source_ref("shared.example", {})
        with self.assertRaisesRegex(InvalidRefError, "^No module downloads sources of type nope.example$"):
            self.registry.check_source_ref("nope.example", {})

    async def test_a_module_whose_settings_fail_is_marked_and_the_rest_register(self) -> None:
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            async with session_factory() as session:
                await self.registry.register_modules_settings(SettingService(session))
        meta = self.registry.modules_by_name["regmeta"]
        self.assertEqual(meta.state, "error")
        self.assertEqual(meta.error, "Settings are broken")
        # The setting of the other one comes from a subpackage of its folder
        async with session_factory() as session:
            self.assertEqual(await SettingService(session).get_value("regdownloader.label"), "From a subpackage")

    async def test_a_module_that_fails_to_start_is_marked_and_the_rest_start(self) -> None:
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            async with session_factory() as session:
                await self.registry.start_modules(ModuleStateService(session))
        meta = self.registry.modules_by_name["regmeta"]
        self.assertEqual(meta.state, "error")
        self.assertEqual(meta.error, "Port in use")
        self.assertFalse(meta.is_running)
        self.assertTrue(self.registry.modules_by_name["regdownloader"].is_running)
        self.assertEqual(self.downloader.events, ["start regdownloader"])

        # Only the modules that run are stopped
        await self.registry.stop_modules()
        self.assertEqual(self.downloader.events, ["start regdownloader", "stop regdownloader"])
        self.assertFalse(self.registry.modules_by_name["regdownloader"].is_running)


if __name__ == "__main__":
    unittest.main()
