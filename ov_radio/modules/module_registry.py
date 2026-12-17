import importlib
import importlib.util
import logging
import sys
import tomllib
import types
from functools import lru_cache
from pathlib import Path
from typing import Any

from ov_radio.modules.invalid_ref_error import InvalidRefError
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService

logger = logging.getLogger(__name__)

PARENT_PACKAGE = "ov_radio_loaded_modules"
DEFAULT_PRIORITY = 100


class ModuleRegistry:
    def __init__(self) -> None:
        self.modules_by_name: dict[str, LoadedModule] = {}

    def load_modules(self, modules_dir: Path) -> None:
        self.make_parent_package()

        # A module that fails stays listed with its error; the others go on
        for module_folder in sorted(modules_dir.iterdir()):
            manifest_path = module_folder / "manifest.toml"
            if not manifest_path.is_file():
                continue
            try:
                loaded = self.load_module(module_folder, manifest_path)
            except Exception as error:
                logger.exception(f"Module {module_folder.name} failed to load")
                loaded = LoadedModule(module_folder.name, "", DEFAULT_PRIORITY, "error", str(error), None)
            self.modules_by_name[loaded.name] = loaded

    def make_parent_package(self) -> None:
        # Parent package of every module, created once without touching sys.path
        if PARENT_PACKAGE not in sys.modules:
            parent_package = types.ModuleType(PARENT_PACKAGE)
            parent_package.__path__ = []
            sys.modules[PARENT_PACKAGE] = parent_package

    def load_module(self, module_folder: Path, manifest_path: Path) -> LoadedModule:
        with manifest_path.open("rb") as manifest_file:
            manifest = tomllib.load(manifest_file)
        for key in ("name", "version", "entry"):
            if key not in manifest:
                raise ValueError(f"manifest.toml of {module_folder.name} has no {key}")

        name = manifest["name"]
        module_name, class_name = manifest["entry"].split(":")

        # The folder is imported as a package
        package_name = f"{PARENT_PACKAGE}.{name}"
        spec = importlib.util.spec_from_file_location(
            package_name,
            module_folder / "__init__.py",
            submodule_search_locations=[str(module_folder)],
        )
        package = importlib.util.module_from_spec(spec)
        sys.modules[package_name] = package
        spec.loader.exec_module(package)

        # The module class, a subclass of Module
        python_module = importlib.import_module(f"{package_name}.{module_name}")
        module_class = getattr(python_module, class_name)
        if not issubclass(module_class, Module):
            raise TypeError(f"{manifest['entry']} is not a subclass of Module")

        instance = module_class()
        instance.name = name
        instance.version = manifest["version"]
        priority = manifest.get("priority", DEFAULT_PRIORITY)
        logger.info(f"Module {name} {instance.version} loaded")
        return LoadedModule(name, instance.version, priority, "loaded", None, instance)

    def sort_module_key(self, loaded: LoadedModule) -> tuple[int, str]:
        return (loaded.priority, loaded.name)

    def list_loaded_modules(self) -> list[LoadedModule]:
        loaded_modules = list(self.modules_by_name.values())
        loaded_modules.sort(key=self.sort_module_key)
        return loaded_modules

    def list_download_modules(self) -> list[Module]:
        modules = []
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and loaded.instance.has_download():
                modules.append(loaded.instance)
        return modules

    def list_download_types(self) -> list[dict[str, Any]]:
        # Every source type with the module that downloads it and the fields of its ref
        download_types = []
        for module in self.list_download_modules():
            for source_type in module.SOURCE_TYPES:
                download_type = {
                    "type": source_type,
                    "module": module.name,
                    "is_single": source_type in module.SINGLE_SOURCE_TYPES,
                    "fields": module.list_ref_fields(source_type),
                }
                download_types.append(download_type)
        return download_types

    def find_source_module(self, source_type: str) -> Module:
        # The first download module that lists the type
        for module in self.list_download_modules():
            if source_type in module.SOURCE_TYPES:
                return module
        raise InvalidRefError(f"No module downloads sources of type {source_type}")

    def check_source_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        module = self.find_source_module(source_type)
        module.check_ref(source_type, ref)

    def list_meta_modules(self) -> list[Module]:
        modules = []
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and loaded.instance.has_meta():
                modules.append(loaded.instance)
        return modules

    def list_enabled_meta_modules(self) -> list[Module]:
        modules = []
        for module in self.list_meta_modules():
            if self.is_module_enabled(module.name):
                modules.append(module)
        return modules

    async def register_modules_settings(self, setting_service: SettingService) -> None:
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            try:
                await loaded.instance.register_module_settings(setting_service)
            except Exception as error:
                self.mark_module_failed(loaded, "register its settings", error)

    # region Switch

    # Every installed module has a switch of the core (module_states), whatever the module is: one switched off is not
    # started, the download flow parks the works of its sources and the meta worker skips it

    async def start_modules(self, state_service: ModuleStateService) -> None:
        # The switches are read once; only the modules switched on start
        enabled_by_name = await state_service.find_enabled_by_name(list(self.modules_by_name))
        for loaded in self.list_loaded_modules():
            loaded.is_enabled = enabled_by_name[loaded.name]
            if loaded.instance is not None and loaded.is_enabled:
                await self.start_module(loaded)

    def is_module_enabled(self, name: str) -> bool:
        return self.modules_by_name[name].is_enabled

    async def stop_modules(self) -> None:
        for loaded in self.list_loaded_modules():
            await self.stop_module(loaded)

    async def start_module(self, loaded: LoadedModule) -> None:
        try:
            await loaded.instance.start_module()
        except Exception as error:
            self.mark_module_failed(loaded, "start", error)
            return
        # A start that works clears the error of an earlier one
        loaded.state = "loaded"
        loaded.error = None
        loaded.is_running = True
        logger.info(f"Module {loaded.name} started")

    async def stop_module(self, loaded: LoadedModule) -> None:
        if not loaded.is_running:
            return
        loaded.is_running = False
        try:
            await loaded.instance.stop_module()
        except Exception as error:
            self.mark_module_failed(loaded, "stop", error)
            return
        logger.info(f"Module {loaded.name} stopped")

    async def switch_module(self, name: str, is_enabled: bool, state_service: ModuleStateService) -> bool:
        # Saves the switch and starts or stops the module at once; True when it has just started
        loaded = self.modules_by_name.get(name)
        if loaded is None:
            raise LookupError(f"Module {name} is not installed")
        await state_service.save_switch(name, is_enabled)
        loaded.is_enabled = is_enabled
        if loaded.instance is None:
            return False
        if is_enabled and not loaded.is_running:
            await self.start_module(loaded)
            return loaded.is_running
        if not is_enabled:
            await self.stop_module(loaded)
        return False

    # endregion

    def mark_module_failed(self, loaded: LoadedModule, action: str, error: Exception) -> None:
        logger.exception(f"Module {loaded.name} failed to {action}")
        loaded.state = "error"
        loaded.error = str(error)


@lru_cache
def get_module_registry() -> ModuleRegistry:
    return ModuleRegistry()
