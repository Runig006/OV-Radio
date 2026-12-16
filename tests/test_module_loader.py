import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ov_radio.modules.base.loader import load_modules, make_platform_tag
from ov_radio.modules.base.manifest import parse_manifest
from ov_radio.modules.base.setting_definition import SettingDefinition, fill_values
from ov_radio.modules.base.registry import ModuleRegistry
from tests.module_samples import (
    FAILING_REGISTER_CODE,
    METADATA_CODE,
    METADATA_MANIFEST,
    PLAIN_CODE,
    DOWNLOADER_CODE,
    DOWNLOADER_MANIFEST,
    make_plugin,
)


class FakeReader:
    # Settings reader over a dict; a key that is not in it reads as None
    def __init__(self, values: dict[str, Any]) -> None:
        self.values = values

    async def __call__(self, key: str) -> Any:
        return self.values.get(key)


class PluginFolderCase(unittest.TestCase):
    # Plugins live in a temporary plugins folder removed after each test

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.plugins_dir = Path(self.temp_dir.name)

        # sys.path is restored whatever a plugin added
        saved_path = list(sys.path)
        self.addCleanup(self.restore_path, saved_path)

    def restore_path(self, saved_path: list[str]) -> None:
        sys.path[:] = saved_path

    def make_plugin(self, name: str, manifest: str, code: str, files: dict[str, str] | None = None) -> Path:
        return make_plugin(self.plugins_dir, name, manifest, code, files)

    def load_one(self, name: str):
        registry = load_modules(self.plugins_dir)
        for module in registry.list_modules():
            if module.name == name:
                return module
        self.fail(f"{name} was not found")


class TestManifest(PluginFolderCase):
    def test_valid_manifest(self) -> None:
        directory = self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra='platforms = ["win32_amd64"]\n[rate_limits]\n"demo.example" = 2'), DOWNLOADER_CODE)
        manifest = parse_manifest(directory / "manifest.toml")

        # Fields
        self.assertEqual(manifest.name, "demo")
        self.assertEqual(manifest.entry, "main:Plugin")
        self.assertEqual(manifest.platforms, ["win32_amd64"])
        self.assertEqual(manifest.rate_limits, {"demo.example": 2.0})
        self.assertEqual(
            manifest.settings,
            [SettingDefinition(key="timeout_seconds", type="int", default=60, secret=False, minimum=10, maximum=None)],
        )

    def check_invalid(self, manifest: str, message_part: str) -> None:
        directory = self.make_plugin("demo", manifest, DOWNLOADER_CODE)
        with self.assertRaises(ValueError) as context:
            parse_manifest(directory / "manifest.toml")
        self.assertIn(message_part, str(context.exception))

    def test_name_is_not_folder_name(self) -> None:
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="other", extra=""), "is not the folder name")

    def test_invalid_name(self) -> None:
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="Demo-1", extra=""), "must match")

    def test_type_in_manifest_is_rejected(self) -> None:
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="demo", extra='type = "downloader"'), "'type' is not a manifest field: a module registers its capabilities in register()")

    def test_source_types_in_manifest_are_rejected(self) -> None:
        extra = '[[source_types]]\ntype = "demo"\nurl_patterns = ["demo"]'
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="demo", extra="").replace("[[settings]]", extra + "\n\n[[settings]]", 1), "'source_types' is not a manifest field")

    def test_invalid_toml(self) -> None:
        self.check_invalid("name = ", "invalid TOML")

    def test_default_out_of_range(self) -> None:
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="demo", extra="").replace("default = 60", "default = 5"), "must be at least")

    def test_reserved_setting_key(self) -> None:
        self.check_invalid(DOWNLOADER_MANIFEST.format(name="demo", extra="").replace('key = "timeout_seconds"', 'key = "enabled"'), "reserved")


class TestLoader(PluginFolderCase):
    def test_valid_plugin_loads(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE)
        module = self.load_one("demo")

        # Loaded, instance built with its context
        self.assertEqual(module.state, "loaded")
        self.assertIsNone(module.error)
        self.assertEqual(module.instance.context.name, "demo")
        self.assertEqual(module.instance.context.directory, self.plugins_dir / "demo")
        self.assertEqual(type(module.instance).__module__, "ov_radio_plugins.demo")

    def test_bad_manifest_keeps_the_module_as_error(self) -> None:
        self.make_plugin("demo", "name = \"demo\"", DOWNLOADER_CODE)
        self.make_plugin("fine", METADATA_MANIFEST.format(name="fine"), METADATA_CODE)
        modules = load_modules(self.plugins_dir).list_modules()

        # The bad one is an error with its text, the other one still loads
        self.assertEqual(len(modules), 2)
        self.assertEqual(modules[0].name, "demo")
        self.assertEqual(modules[1].name, "fine")
        self.assertEqual(modules[0].state, "error")
        self.assertIsNone(modules[0].manifest)
        self.assertIn("'version' must be a non-empty string", modules[0].error)
        self.assertEqual(modules[1].state, "loaded")

    def test_import_error(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), "import module_that_does_not_exist\n")
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("ModuleNotFoundError", module.error)
        self.assertIn("module_that_does_not_exist", module.error)
        self.assertNotIn("ov_radio_plugins.demo", sys.modules)

    def test_missing_entry_file(self) -> None:
        directory = self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE)
        (directory / "main.py").unlink()
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("main.py does not exist", module.error)

    def test_missing_entry_class(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), "x = 1\n")
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("Plugin", module.error)

    def test_platform_mismatch_is_unsupported_and_not_imported(self) -> None:
        # The code would fail if it were imported
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra='platforms = ["plan9_mips"]'), "raise RuntimeError('imported')\n")
        module = self.load_one("demo")

        self.assertEqual(module.state, "unsupported")
        self.assertIn(make_platform_tag(), module.error)
        self.assertIsNone(module.instance)

    def test_platform_match_loads(self) -> None:
        extra = f'platforms = ["{make_platform_tag()}", "plan9_mips"]'
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=extra), DOWNLOADER_CODE)

        self.assertEqual(self.load_one("demo").state, "loaded")

    def test_lib_folder_is_added_to_sys_path(self) -> None:
        code = "import demo_helper_lib\n" + DOWNLOADER_CODE
        directory = self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), code, {"lib/demo_helper_lib.py": "VALUE = 1\n"})
        self.addCleanup(sys.modules.pop, "demo_helper_lib", None)
        module = self.load_one("demo")

        self.assertEqual(module.state, "loaded")
        self.assertIn(str(directory / "lib"), sys.path)

    def test_platform_lib_folder_wins(self) -> None:
        code = "import platform_helper_lib\n" + DOWNLOADER_CODE
        files = {
            f"lib/{make_platform_tag()}/platform_helper_lib.py": "VALUE = 1\n",
            "lib/linux_aarch64/platform_helper_lib.py": "raise RuntimeError('wrong platform')\n",
        }
        directory = self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), code, files)
        self.addCleanup(sys.modules.pop, "platform_helper_lib", None)
        module = self.load_one("demo")

        self.assertEqual(module.state, "loaded")
        self.assertIn(str(directory / "lib" / make_platform_tag()), sys.path)
        self.assertNotIn(str(directory / "lib"), sys.path)

    def test_lib_of_other_platforms_only_is_not_added(self) -> None:
        directory = self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE, {"lib/linux_aarch64/some_lib.py": "VALUE = 1\n"})
        module = self.load_one("demo")

        self.assertEqual(module.state, "loaded")
        self.assertNotIn(str(directory / "lib"), sys.path)
        self.assertNotIn(str(directory / "lib" / "linux_aarch64"), sys.path)

    def test_relative_import(self) -> None:
        code = "from .helper import VALUE\n" + DOWNLOADER_CODE + "\nHELPER_VALUE = VALUE\n"
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), code, {"helper.py": "VALUE = 42\n"})
        module = self.load_one("demo")

        self.assertEqual(module.state, "loaded")
        self.assertEqual(sys.modules["ov_radio_plugins.demo"].HELPER_VALUE, 42)

    def test_subpackage_and_resources(self) -> None:
        # A plugin with a subpackage, relative imports across folders and resources read through importlib
        code = "from .parts.deep.value import VALUE\nfrom importlib import resources\n" + DOWNLOADER_CODE + "\nHELPER_VALUE = VALUE\nPARENT_FILES = resources.files('ov_radio_plugins')\nPLUGIN_FILES = resources.files('ov_radio_plugins.demo')\nPARTS_FILES = resources.files('ov_radio_plugins.demo.parts')\n"
        files = {
            "parts/__init__.py": "",
            "parts/deep/__init__.py": "",
            "parts/deep/value.py": "from ..sibling import BASE\n\nVALUE = BASE + 1\n",
            "parts/sibling.py": "BASE = 41\n",
            "parts/data.txt": "resource",
        }
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), code, files)
        module = self.load_one("demo")

        # Loaded, the subpackage code ran and the resources are reachable
        self.assertEqual(module.state, "loaded", module.error)
        plugin_module = sys.modules["ov_radio_plugins.demo"]
        self.assertEqual(plugin_module.HELPER_VALUE, 42)
        self.assertIsNotNone(sys.modules["ov_radio_plugins"].__spec__)
        self.assertEqual(plugin_module.PARTS_FILES.joinpath("data.txt").read_text(encoding="utf-8"), "resource")
        self.assertTrue(plugin_module.PLUGIN_FILES.joinpath("manifest.toml").is_file())

        # Forgetting the plugin forgets its subpackages too
        self.assertIn("ov_radio_plugins.demo.parts.deep.value", sys.modules)
        module = self.load_one("demo")
        self.assertEqual(module.state, "loaded", module.error)

    def test_translations(self) -> None:
        files = {
            "lang/en.json": json.dumps({"module.name": "Demo"}),
            "lang/es.json": json.dumps({"module.name": "Demostración"}),
        }
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE, files)
        module = self.load_one("demo")

        self.assertEqual(module.translations, {"en": {"module.name": "Demo"}, "es": {"module.name": "Demostración"}})

    def test_translations_that_are_not_flat_make_an_error(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE, {"lang/en.json": json.dumps({"module": {"name": "Demo"}})})
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("must be a string", module.error)

    def test_class_that_derives_from_no_base_is_an_error(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), PLAIN_CODE)
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIsNone(module.instance)
        self.assertIn("TypeError", module.error)
        self.assertIn("must derive from Module", module.error)

    def test_class_that_misses_an_abstract_method_is_an_error(self) -> None:
        code = DOWNLOADER_CODE.replace("async def sync", "async def not_sync")
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), code)
        module = self.load_one("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("sync", module.error)

    def test_register_of_both_kinds(self) -> None:
        self.make_plugin("a_downloader", DOWNLOADER_MANIFEST.format(name="a_downloader", extra=""), DOWNLOADER_CODE)
        self.make_plugin("a_meta", METADATA_MANIFEST.format(name="a_meta"), METADATA_CODE)
        registry = load_modules(self.plugins_dir)

        # One module registered a downloader, the other a metadata provider; both are plain Module classes
        self.assertEqual(list(registry.downloaders_by_module.keys()), ["a_downloader"])
        self.assertEqual(registry.downloaders_by_module["a_downloader"][0].TYPE, "demo")
        self.assertEqual(list(registry.providers_by_module.keys()), ["a_meta"])
        self.assertEqual(registry.providers_by_module["a_meta"][0].PROVIDERS, ["demo"])
        self.assertEqual(registry.list_module_providers("a_downloader"), [])
        self.assertEqual(registry.list_module_downloaders("a_meta"), [])

    def test_register_that_fails_is_an_error_and_leaves_nothing(self) -> None:
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), FAILING_REGISTER_CODE)
        registry = load_modules(self.plugins_dir)
        module = registry.get("demo")

        self.assertEqual(module.state, "error")
        self.assertIn("RuntimeError: register failed", module.error)
        self.assertIsNone(module.instance)
        self.assertEqual(registry.downloaders_by_module, {})
        self.assertIsNone(registry.find_downloader("demo"))

    def test_folders_without_manifest_are_ignored(self) -> None:
        (self.plugins_dir / "not_a_plugin").mkdir()
        self.make_plugin("demo", DOWNLOADER_MANIFEST.format(name="demo", extra=""), DOWNLOADER_CODE)
        modules = load_modules(self.plugins_dir).list_modules()

        self.assertEqual(len(modules), 1)
        self.assertEqual(modules[0].name, "demo")

    def test_missing_plugins_folder(self) -> None:
        self.assertEqual(load_modules(self.plugins_dir / "nope").list_modules(), [])


# A module that writes down in its folder when the app starts and stops it
LIFECYCLE_CODE = DOWNLOADER_CODE + """
    async def start(self) -> None:
        with (self.context.directory / "events.txt").open("a", encoding="utf-8") as events:
            events.write("start\\n")

    async def stop(self) -> None:
        with (self.context.directory / "events.txt").open("a", encoding="utf-8") as events:
            events.write("stop\\n")
"""

FAILING_LIFECYCLE_CODE = DOWNLOADER_CODE + """
    async def start(self) -> None:
        raise RuntimeError("start failed")

    async def stop(self) -> None:
        raise RuntimeError("stop failed")
"""


class TestModuleLifecycle(PluginFolderCase, unittest.IsolatedAsyncioTestCase):
    def read_events(self, name: str) -> list[str]:
        path = self.plugins_dir / name / "events.txt"
        if not path.exists():
            return []
        return path.read_text(encoding="utf-8").splitlines()

    async def test_start_and_stop_default_to_nothing(self) -> None:
        self.make_plugin("plain", DOWNLOADER_MANIFEST.format(name="plain", extra=""), DOWNLOADER_CODE)
        registry = load_modules(self.plugins_dir)
        self.assertIsNone(await registry.get("plain").instance.start())
        self.assertIsNone(await registry.get("plain").instance.stop())

    async def test_a_downloader_that_does_not_search_answers_none(self) -> None:
        # None is "cannot search"; an empty list is "searched and found nothing"
        self.make_plugin("plain", DOWNLOADER_MANIFEST.format(name="plain", extra=""), DOWNLOADER_CODE)
        downloader = load_modules(self.plugins_dir).get("plain").instance.downloader
        self.assertIsNone(await downloader.search("anything", 5, {}))

    async def test_the_registry_starts_and_stops_every_loaded_module(self) -> None:
        self.make_plugin("a_life", DOWNLOADER_MANIFEST.format(name="a_life", extra=""), LIFECYCLE_CODE)
        self.make_plugin("b_life", DOWNLOADER_MANIFEST.format(name="b_life", extra=""), LIFECYCLE_CODE)
        self.make_plugin("broken", "name = ", LIFECYCLE_CODE)
        registry = load_modules(self.plugins_dir)

        await registry.start_modules()
        self.assertEqual(self.read_events("a_life"), ["start"])
        self.assertEqual(self.read_events("b_life"), ["start"])
        await registry.stop_modules()
        self.assertEqual(self.read_events("a_life"), ["start", "stop"])
        self.assertEqual(self.read_events("b_life"), ["start", "stop"])
        self.assertFalse((self.plugins_dir / "broken" / "events.txt").exists())

    async def test_a_module_that_fails_to_start_is_logged_and_the_rest_start(self) -> None:
        self.make_plugin("a_bad", DOWNLOADER_MANIFEST.format(name="a_bad", extra=""), FAILING_LIFECYCLE_CODE)
        self.make_plugin("b_good", DOWNLOADER_MANIFEST.format(name="b_good", extra=""), LIFECYCLE_CODE)
        registry = load_modules(self.plugins_dir)

        with self.assertLogs("ov_radio.modules.base.registry", level="ERROR") as logs:
            await registry.start_modules()
        self.assertIn("Module a_bad failed to start", logs.output[0])
        self.assertIn("start failed", logs.output[0])
        self.assertEqual(self.read_events("b_good"), ["start"])

        # It marks nothing: the module is still loaded
        self.assertEqual(registry.get("a_bad").state, "loaded")

    async def test_stop_runs_for_every_module_whatever_one_raised(self) -> None:
        self.make_plugin("a_bad", DOWNLOADER_MANIFEST.format(name="a_bad", extra=""), FAILING_LIFECYCLE_CODE)
        self.make_plugin("b_good", DOWNLOADER_MANIFEST.format(name="b_good", extra=""), LIFECYCLE_CODE)
        registry = load_modules(self.plugins_dir)

        with self.assertLogs("ov_radio.modules.base.registry", level="ERROR") as logs:
            await registry.stop_modules()
        self.assertIn("Module a_bad failed to stop", logs.output[0])
        self.assertEqual(self.read_events("b_good"), ["stop"])


class TestRegistry(PluginFolderCase, unittest.IsolatedAsyncioTestCase):
    def build_registry(self) -> ModuleRegistry:
        self.make_plugin("b_downloader", DOWNLOADER_MANIFEST.format(name="b_downloader", extra=""), DOWNLOADER_CODE)
        self.make_plugin("a_downloader", DOWNLOADER_MANIFEST.format(name="a_downloader", extra=""), DOWNLOADER_CODE)
        self.make_plugin("meta_one", METADATA_MANIFEST.format(name="meta_one"), METADATA_CODE)
        self.make_plugin("meta_two", METADATA_MANIFEST.format(name="meta_two"), METADATA_CODE)
        self.make_plugin("meta_three", METADATA_MANIFEST.format(name="meta_three"), METADATA_CODE)
        self.make_plugin("broken", "name = ", DOWNLOADER_CODE)
        return load_modules(self.plugins_dir)

    def test_list_and_get(self) -> None:
        registry = self.build_registry()

        names = []
        for module in registry.list_modules():
            names.append(module.name)
        self.assertEqual(names, ["a_downloader", "b_downloader", "broken", "meta_one", "meta_three", "meta_two"])
        self.assertEqual(registry.get("broken").state, "error")
        self.assertIsNone(registry.get("nope"))

    def test_find_downloader_does_not_look_at_enabled(self) -> None:
        registry = self.build_registry()

        module, downloader = registry.find_downloader("demo")
        self.assertEqual(module.name, "a_downloader")
        self.assertEqual(downloader.TYPE, "demo")
        self.assertIsNone(registry.find_downloader("nothing"))

    async def list_downloader_names(self, registry: ModuleRegistry, settings: dict[str, bool]) -> list[tuple[str, str]]:
        # Type and module name of every downloader of an enabled module
        names: list[tuple[str, str]] = []
        for module, downloader in await registry.list_downloaders(FakeReader(settings)):
            names.append((downloader.TYPE, module.name))
        return names

    async def test_list_downloaders_shows_a_type_once_for_the_first_enabled_module(self) -> None:
        registry = self.build_registry()

        names = await self.list_downloader_names(registry, {"modules.a_downloader.enabled": True, "modules.b_downloader.enabled": True})
        self.assertEqual(names, [("demo", "a_downloader")])
        names = await self.list_downloader_names(registry, {"modules.a_downloader.enabled": False, "modules.b_downloader.enabled": True})
        self.assertEqual(names, [("demo", "b_downloader")])
        self.assertEqual(await self.list_downloader_names(registry, {}), [])

    async def test_downloader_for_type_skips_disabled(self) -> None:
        registry = self.build_registry()

        module, downloader = await registry.downloader_for_type("demo", FakeReader({"modules.a_downloader.enabled": True, "modules.b_downloader.enabled": True}))
        self.assertEqual(module.name, "a_downloader")
        module, downloader = await registry.downloader_for_type("demo", FakeReader({"modules.a_downloader.enabled": False, "modules.b_downloader.enabled": True}))
        self.assertEqual(module.name, "b_downloader")
        self.assertIsNone(await registry.downloader_for_type("demo", FakeReader({})))
        self.assertIsNone(await registry.downloader_for_type("unknown", FakeReader({"modules.a_downloader.enabled": True})))

    async def test_metadata_chain_order(self) -> None:
        registry = self.build_registry()
        values = {
            "metadata.order": ["meta_two", "nope", "broken", "meta_one", "meta_two"],
            "modules.meta_one.enabled": True,
            "modules.meta_two.enabled": True,
            "modules.meta_three.enabled": True,
        }
        chain = await registry.metadata_chain(FakeReader(values))

        # Listed ones in order (a downloader module and a repeated name are skipped), the missing one last
        names = []
        for module, provider in chain:
            names.append(module.name)
            self.assertEqual(provider.PROVIDERS, ["demo"])
        self.assertEqual(names, ["meta_two", "meta_one", "meta_three"])

    async def test_metadata_chain_skips_disabled(self) -> None:
        registry = self.build_registry()
        values = {
            "metadata.order": ["meta_two", "meta_one"],
            "modules.meta_one.enabled": True,
            "modules.meta_two.enabled": False,
            "modules.meta_three.enabled": False,
        }
        chain = await registry.metadata_chain(FakeReader(values))

        self.assertEqual(len(chain), 1)
        self.assertEqual(chain[0][0].name, "meta_one")



class TestSettingDefinitions(unittest.TestCase):
    # The definitions of module settings are also the ones of the options of a source
    DEFINITIONS = [
        SettingDefinition(key="quality", type="string", default="high", choices=["low", "high"]),
        SettingDefinition(key="limit", type="int", default=10, minimum=1, maximum=50),
        SettingDefinition(key="note", type="string"),
    ]

    def test_fill_values_defaults_what_is_missing(self) -> None:
        filled = fill_values(self.DEFINITIONS, {"limit": 5}, "demo source options")

        self.assertEqual(filled, {"quality": "high", "limit": 5, "note": None})

    def test_fill_values_rejects_an_unknown_key(self) -> None:
        with self.assertRaises(ValueError) as context:
            fill_values(self.DEFINITIONS, {"nope": 1}, "demo source options")

        self.assertIn("demo source options: unknown key 'nope'", str(context.exception))

    def test_fill_values_checks_type_range_and_choices(self) -> None:
        for values in ({"limit": "5"}, {"limit": 0}, {"limit": 51}, {"quality": "medium"}, {"quality": None}):
            with self.assertRaises(ValueError, msg=str(values)):
                fill_values(self.DEFINITIONS, values, "demo source options")

    def test_choices_apply_to_every_item_of_a_list(self) -> None:
        definition = SettingDefinition(key="kinds", type="list", default=["a"], choices=["a", "b"])

        definition.validate_value(["a", "b"])
        with self.assertRaises(ValueError):
            definition.validate_value(["a", "c"])

    def test_serialize_hides_the_default_of_a_secret(self) -> None:
        definition = SettingDefinition(key="token", type="string", default="x", secret=True)

        self.assertIsNone(definition.serialize()["default"])
        self.assertEqual(self.DEFINITIONS[0].serialize()["choices"], ["low", "high"])


class TestManifestChoices(PluginFolderCase):
    def test_choices_are_read(self) -> None:
        manifest_text = DOWNLOADER_MANIFEST.format(name="demo", extra="") + '\n[[settings]]\nkey = "quality"\ntype = "string"\ndefault = "high"\nchoices = ["low", "high"]\n'
        directory = self.make_plugin("demo", manifest_text, DOWNLOADER_CODE)
        manifest = parse_manifest(directory / "manifest.toml")

        self.assertEqual(manifest.settings[1].choices, ["low", "high"])

    def test_a_default_out_of_the_choices_is_rejected(self) -> None:
        manifest_text = DOWNLOADER_MANIFEST.format(name="demo", extra="") + '\n[[settings]]\nkey = "quality"\ntype = "string"\ndefault = "medium"\nchoices = ["low", "high"]\n'
        directory = self.make_plugin("demo", manifest_text, DOWNLOADER_CODE)

        with self.assertRaises(ValueError) as context:
            parse_manifest(directory / "manifest.toml")
        self.assertIn("must be one of", str(context.exception))


if __name__ == "__main__":
    unittest.main()
