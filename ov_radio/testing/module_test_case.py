from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from pathlib import Path

from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.testing.module_folders import load_module_folder, register_external_keys


class ModuleTestCase(DatabaseTestCase):
    # A test of a module, in modules/<name>/tests: MODULE_DIR is the folder of the module, loaded once in the run. In
    # each test it is the only module of the registry, loaded, switched on and started, in self.loaded and self.module.
    # Its external keys are registered too, and those of KEY_MODULE_DIRS: the other modules whose keys it uses
    MODULE_DIR: Path
    KEY_MODULE_DIRS: tuple[Path, ...] = ()

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        found = load_module_folder(self.MODULE_DIR)
        self.loaded = LoadedModule(found.name, found.version, found.priority, "loaded", None, found.instance)
        self.module = found.instance
        get_module_registry().modules_by_name[found.name] = self.loaded

        # The settings of the module are registered before it starts, as the app does
        await self.register_settings()
        await get_module_registry().start_module(self.loaded)
        register_external_keys(self.MODULE_DIR)
        for folder in self.KEY_MODULE_DIRS:
            register_external_keys(folder)
