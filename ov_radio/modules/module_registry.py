import importlib
import importlib.util
import json
import logging
import sys
import tomllib
import types
from functools import lru_cache
from pathlib import Path
from typing import Any

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import Song
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService

logger = logging.getLogger(__name__)

PARENT_PACKAGE = "ov_radio_loaded_modules"
LOCALES_FOLDER = "locales"
# The groups of texts the front has of its own: the texts of a module go under its name, which cannot be one of them
FRONT_TEXT_GROUPS = (
    "actions",
    "apiKeys",
    "app",
    "browse",
    "crud",
    "fields",
    "groups",
    "moduleSettings",
    "playlistsongs",
    "radio",
    "validations",
)
DEFAULT_PRIORITY = 100


class ModuleRegistry:
    def __init__(self) -> None:
        self.modules_by_name: dict[str, LoadedModule] = {}
        self.external_keys_by_name: dict[str, ExternalKey] = {}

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
        self.check_external_keys()

    # region External keys

    def check_external_keys(self) -> None:
        # A module with a wrong key fails; so do all the modules that declare a key of the same name in another way
        declarations = []
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            try:
                self.check_external_id_methods(loaded.name, loaded.instance)
                keys = self.build_external_keys(loaded.instance)
            except ValueError as error:
                self.fail_module_at_load(loaded, error)
                continue
            for key in keys:
                declarations.append((loaded, key))

        conflicts = self.find_conflicting_external_keys(declarations)
        for loaded, key in declarations:
            if key.name not in conflicts or loaded.instance is None:
                continue
            names = " and ".join(conflicts[key.name])
            error = ValueError(f"External key {key.name} is declared differently by {names}")
            self.fail_module_at_load(loaded, error)

        for loaded, key in declarations:
            if loaded.instance is None or key.name in self.external_keys_by_name:
                continue
            self.external_keys_by_name[key.name] = key

    def check_external_id_methods(self, name: str, instance: Module) -> None:
        # A module that declares keys must say how its ids are built and read
        if not instance.EXTERNAL_KEYS:
            return
        for method_name in ("build_external_id", "read_external_id"):
            if getattr(type(instance), method_name) is getattr(Module, method_name):
                raise ValueError(f"Module {name} declares EXTERNAL_KEYS but does not override {method_name}")

    def build_external_keys(self, instance: Module) -> list[ExternalKey]:
        keys = []
        for name, definition in instance.EXTERNAL_KEYS.items():
            keys.append(ExternalKey(name, definition))
        return keys

    def find_conflicting_external_keys(
            self, declarations: list[tuple[LoadedModule, ExternalKey]]) -> dict[str, list[str]]:
        # The keys declared differently, with the names of the modules that declare them
        first_by_name: dict[str, ExternalKey] = {}
        names_by_name: dict[str, list[str]] = {}
        conflicting_names = set()
        for loaded, key in declarations:
            if key.name not in first_by_name:
                first_by_name[key.name] = key
                names_by_name[key.name] = []
            names_by_name[key.name].append(loaded.name)
            if not first_by_name[key.name].has_same_definition(key):
                conflicting_names.add(key.name)
        conflicts = {}
        for name in conflicting_names:
            conflicts[name] = names_by_name[name]
        return conflicts

    def fail_module_at_load(self, loaded: LoadedModule, error: Exception) -> None:
        # The state of a module that did not load: listed with its error, never started
        logger.error(f"Module {loaded.name} failed: {error}")
        loaded.state = "error"
        loaded.error = str(error)
        loaded.instance = None

    def find_external_key(self, name: str) -> ExternalKey:
        if name not in self.external_keys_by_name:
            raise NotFoundError(f"No module declares the external key {name}")
        return self.external_keys_by_name[name]

    def list_external_keys(self) -> list[ExternalKey]:
        return list(self.external_keys_by_name.values())

    def has_external_key_for_entity(self, provider: str, key_type: str, entity: str) -> bool:
        # True when a loaded module declares the provider and the key type is one of that entity
        if provider not in self.external_keys_by_name:
            return False
        key = self.external_keys_by_name[provider]
        if key_type not in key.key_types:
            return False
        return key.is_for_entity(key_type, entity)

    def find_external_key_module(self, provider: str) -> Module:
        # The first loaded module that declares the provider builds and reads its ids
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and provider in loaded.instance.EXTERNAL_KEYS:
                return loaded.instance
        raise LookupError(f"No module declares the external key {provider}")

    def find_external_id_module(self, provider: str, key_type: str) -> Module:
        module = self.find_external_key_module(provider)
        if key_type not in self.find_external_key(provider).key_types:
            raise ValueError(f"The external key {provider} has no key type {key_type}")
        return module

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        module = self.find_external_id_module(provider, key_type)
        return module.build_external_id(provider, key_type, values)

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        module = self.find_external_id_module(provider, key_type)
        return module.read_external_id(provider, key_type, external_id)

    # endregion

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
        if name in FRONT_TEXT_GROUPS:
            raise ValueError(f"The module name {name} is a group of texts of the front")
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
        instance.locales = self.read_locales(module_folder)
        priority = manifest.get("priority", DEFAULT_PRIORITY)
        logger.info(f"Module {name} {instance.version} loaded")
        return LoadedModule(name, instance.version, priority, "loaded", None, instance)

    def build_texts_by_locale(self) -> dict[str, dict[str, Any]]:
        # The texts of every loaded module by locale, each under the name of its module
        texts_by_locale: dict[str, dict[str, Any]] = {}
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            for locale, module_texts in loaded.instance.locales.items():
                texts_by_locale.setdefault(locale, {})
                texts_by_locale[locale][loaded.name] = module_texts
        return texts_by_locale

    def read_locales(self, module_folder: Path) -> dict[str, dict[str, Any]]:
        # The texts of the module by locale, from the json files of its locales folder
        locales: dict[str, dict[str, Any]] = {}
        for path in sorted((module_folder / LOCALES_FOLDER).glob("*.json")):
            locales[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        return locales

    def sort_module_key(self, loaded: LoadedModule) -> tuple[int, str]:
        return (loaded.priority, loaded.name)

    def list_loaded_modules(self) -> list[LoadedModule]:
        loaded_modules = list(self.modules_by_name.values())
        loaded_modules.sort(key=self.sort_module_key)
        return loaded_modules

    # The loaded modules that have the capability, in the order of list_loaded_modules
    def get_modules_with(self, capability: ModuleCapability) -> list[Module]:
        modules = []
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and loaded.instance.has_capability(capability):
                modules.append(loaded.instance)
        return modules

    def get_running_modules_with(self, capability: ModuleCapability) -> list[Module]:
        modules = []
        for module in self.get_modules_with(capability):
            if self.is_module_running(module.name):
                modules.append(module)
        return modules

    def list_download_types(self) -> list[dict[str, Any]]:
        # Every source type with the module that downloads it and the fields of its ref
        download_types = []
        for module in self.get_modules_with(ModuleCapability.DOWNLOAD):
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
        for module in self.get_modules_with(ModuleCapability.DOWNLOAD):
            if source_type in module.SOURCE_TYPES:
                return module
        raise InvalidRefError(f"No module downloads sources of type {source_type}")

    def check_source_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        module = self.find_source_module(source_type)
        module.check_ref(source_type, ref)

    def list_song_downloads(self, song: Song) -> list[dict[str, str]]:
        # The running modules that download a single song, each from the first external id the song has of the keys it
        # declares
        downloads = []
        for loaded in self.list_loaded_modules():
            if not loaded.is_running or not loaded.instance.has_capability(ModuleCapability.SONG_SOURCE):
                continue
            for external_id in song.external_ids:
                if external_id.provider in loaded.instance.EXTERNAL_KEYS:
                    download = {
                        "module": loaded.name,
                        "provider": external_id.provider,
                        "key_type": external_id.key_type,
                        "external_id": external_id.external_id,
                    }
                    downloads.append(download)
                    break
        return downloads

    def find_song_download(self, song: Song, module_name: str) -> dict[str, str]:
        # The first external id of the song the module downloads it from
        for download in self.list_song_downloads(song):
            if download["module"] == module_name:
                return download
        raise NotFoundError(f"{module_name} is no running module that downloads song {song.id}")

    def find_module(self, name: str) -> Module:
        return self.modules_by_name[name].instance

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

    def is_module_running(self, name: str) -> bool:
        return self.modules_by_name[name].is_running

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
            raise NotFoundError(f"Module {name} is not installed")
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
