from ov_radio.testing.test_environment import TEMP_DIR

import json
import unittest
from pathlib import Path
from typing import Any

from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.services.logs.log_writer import LogWriter
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.system.cleaner_worker import get_cleaner_worker

REPO_DIR = Path(__file__).resolve().parents[1]
MODULES_DIR = REPO_DIR / "modules"
FRONT_LOCALES_DIR = REPO_DIR / "frontend" / "src" / "locales"
LOCALES = ("es", "en")


class RecordedSettings:
    # Takes the place of the SettingService: it keeps the options of every key registered, nothing is saved

    def __init__(self) -> None:
        self.options_by_key: dict[str, dict[str, Any]] = {}

    async def register(self, key: str, setting_type: str, default: Any, options: dict[str, Any]) -> None:
        self.options_by_key[key] = options


class SettingTextsTest(unittest.IsolatedAsyncioTestCase):
    # Every setting the settings page shows has its label in every locale: the system ones in moduleSettings.json of
    # the front, the ones of a module in its own locales

    async def record_settings(self) -> tuple[RecordedSettings, ModuleRegistry]:
        settings = RecordedSettings()
        await LogWriter(TEMP_DIR / "texts-logs").register_settings(settings)
        await get_download_worker().register_download_settings(settings)
        await get_meta_worker().register_meta_settings(settings)
        await get_discover_worker().register_discover_settings(settings)
        await get_suggest_worker().register_suggest_settings(settings)
        await get_find_worker().register_find_settings(settings)
        await get_cleaner_worker().register_settings(settings)
        registry = ModuleRegistry()
        registry.load_modules(MODULES_DIR)
        for loaded in registry.list_loaded_modules():
            self.assertIsNotNone(loaded.instance, f"{loaded.name} did not load: {loaded.error}")
            await loaded.instance.register_module_settings(settings)
        return settings, registry

    def find_label(self, key: str, locale: str, registry: ModuleRegistry) -> Any:
        group, _, rest = key.partition(".")
        if group in registry.modules_by_name:
            texts = json.loads((MODULES_DIR / group / "locales" / f"{locale}.json").read_text(encoding="utf-8"))
            return texts.get("settings", {}).get(rest, {}).get("label")
        texts = json.loads((FRONT_LOCALES_DIR / locale / "moduleSettings.json").read_text(encoding="utf-8"))
        return texts["core"]["settings"].get(group, {}).get(rest, {}).get("label")

    async def test_every_shown_setting_has_its_label_in_every_locale(self) -> None:
        settings, registry = await self.record_settings()
        missing = []
        for key, options in settings.options_by_key.items():
            if options.get("is_hidden"):
                continue
            for locale in LOCALES:
                if not self.find_label(key, locale, registry):
                    missing.append(f"{locale} {key}")
        self.assertEqual(missing, [])

    async def test_every_module_has_its_name_and_intro_in_every_locale(self) -> None:
        missing = []
        for manifest_path in sorted(MODULES_DIR.glob("*/manifest.toml")):
            for locale in LOCALES:
                locale_path = manifest_path.parent / "locales" / f"{locale}.json"
                texts = json.loads(locale_path.read_text(encoding="utf-8"))
                for key in ("module_name", "intro"):
                    if not texts.get(key):
                        missing.append(f"{manifest_path.parent.name} {locale} {key}")
        self.assertEqual(missing, [])

    async def test_every_module_names_its_type(self) -> None:
        _, registry = await self.record_settings()
        untyped = []
        for loaded in registry.list_loaded_modules():
            if loaded.module_type == "other":
                untyped.append(loaded.name)
        self.assertEqual(untyped, [])
