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

from ov_radio.database.sessions import session_factory
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.loaded_module import DEFAULT_MODULE_TYPE, MODULE_TYPES, LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_blocks import ModuleBlocks
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService

logger = logging.getLogger(__name__)

PARENT_PACKAGE = "ov_radio_loaded_modules"
LOCALES_FOLDER = "locales"
# The groups of texts the front has of its own: the texts of a module go under its name, which cannot be one of them
FRONT_TEXT_GROUPS = (
    "accounts",
    "actions",
    "apiKeys",
    "app",
    "browse",
    "crud",
    "fields",
    "groups",
    "moduleSettings",
    "party",
    "playlistsongs",
    "radio",
    "radios",
    "sharing",
    "validations",
)
DEFAULT_PRIORITY = 100


class ModuleRegistry:
    def __init__(self) -> None:
        self.modules_by_name: dict[str, LoadedModule] = {}
        self.external_keys_by_name: dict[str, ExternalKey] = {}

        # What the outside services refuse, by module; memory only
        self.blocks = ModuleBlocks()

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
        self.check_accounts()
        self.check_meta_requires()

    # region Accounts

    def check_accounts(self) -> None:
        # The account names are unique among the modules, in the order of list_loaded_modules: a module that declares one an
        # earlier module has, one without scopes, or a DOWNLOAD_ACCOUNT that is none of its own, fails
        module_name_by_account: dict[str, str] = {}
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            try:
                self.check_module_accounts(loaded.name, loaded.instance, module_name_by_account)
            except ValueError as error:
                self.fail_module_at_load(loaded, error)
                continue
            for account_class in loaded.instance.ACCOUNTS:
                module_name_by_account[account_class.NAME] = loaded.name

    def check_module_accounts(self, name: str, instance: Module, module_name_by_account: dict[str, str]) -> None:
        own_names = []
        for account_class in instance.ACCOUNTS:
            if account_class.NAME in module_name_by_account:
                raise ValueError(f"Account {account_class.NAME} is already declared by module {module_name_by_account[account_class.NAME]}")
            if account_class.NAME in own_names:
                raise ValueError(f"Module {name} declares the account {account_class.NAME} twice")
            if not account_class.SCOPES:
                raise ValueError(f"Account {account_class.NAME} of module {name} has no scopes")
            own_names.append(account_class.NAME)
        if instance.DOWNLOAD_ACCOUNT is not None and instance.DOWNLOAD_ACCOUNT not in own_names:
            raise ValueError(f"DOWNLOAD_ACCOUNT {instance.DOWNLOAD_ACCOUNT} of module {name} is not one of its ACCOUNTS")

    def list_account_types(self) -> list[dict[str, Any]]:
        # The types of the running modules, with the fields their screen asks for
        account_types = []
        for loaded in self.list_loaded_modules():
            if not loaded.is_running:
                continue
            for account_class in loaded.instance.ACCOUNTS:
                scopes = []
                for scope in account_class.SCOPES:
                    scopes.append(scope.value)
                account_type = {
                    "name": account_class.NAME,
                    "module": loaded.name,
                    "scopes": scopes,
                    "fields": account_class.list_fields(),
                }
                account_types.append(account_type)
        return account_types

    def find_account_type(self, name: str) -> tuple[Module, type[ExternalAccount]]:
        # The module and the class of an account type of a running module
        for loaded in self.list_loaded_modules():
            if not loaded.is_running:
                continue
            for account_class in loaded.instance.ACCOUNTS:
                if account_class.NAME == name:
                    return loaded.instance, account_class
        raise NotFoundError(f"No running module has the account {name}")

    def find_account_module_name(self, name: str) -> str:
        # The module that declares the account, running or not: its blocks go with the account
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            for account_class in loaded.instance.ACCOUNTS:
                if account_class.NAME == name:
                    return loaded.name
        raise NotFoundError(f"No module has the account {name}")

    def list_running_account_names(self) -> list[str]:
        names = []
        for loaded in self.list_loaded_modules():
            if not loaded.is_running:
                continue
            for account_class in loaded.instance.ACCOUNTS:
                names.append(account_class.NAME)
        return names

    # endregion

    # region External keys

    def check_external_keys(self) -> None:
        # In the order of list_loaded_modules: a module with a wrong key fails, and so does one that declares a provider of
        # a module before it with another icon, or one of its key types in another way. The provider gets the key types of
        # every module that did not fail
        for loaded in self.list_loaded_modules():
            if loaded.instance is None:
                continue
            try:
                self.check_external_id_methods(loaded.name, loaded.instance)
                keys = self.build_external_keys(loaded.instance)
                self.check_declared_external_keys(keys)
            except ValueError as error:
                self.fail_module_at_load(loaded, error)
                continue
            for key in keys:
                self.add_external_key(key)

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

    def check_declared_external_keys(self, keys: list[ExternalKey]) -> None:
        # The keys of a module against the ones the modules before it declared
        for key in keys:
            if key.name not in self.external_keys_by_name:
                continue
            declared = self.external_keys_by_name[key.name]
            if declared.icon != key.icon:
                module = self.find_external_key_module(key.name)
                raise ValueError(f"External key {key.name} is declared with another icon by {module.name}")
            key_type = declared.find_different_key_type(key)
            if key_type is not None:
                module = self.find_external_id_module(key.name, key_type)
                raise ValueError(f"External key {key.name} key type {key_type} is declared differently by {module.name}")

    def add_external_key(self, key: ExternalKey) -> None:
        # A provider declared again gets the key types it did not have
        if key.name in self.external_keys_by_name:
            self.external_keys_by_name[key.name].add_key_types(key)
        else:
            self.external_keys_by_name[key.name] = key

    # region Requires

    def check_meta_requires(self) -> None:
        # A module that requires a provider no other module declares fails, and so do the modules that require each
        # other's ids, and the ones after them. The check goes again until a pass fails none: the owner of a provider
        # may fail later in the same pass
        failed_in_pass = True
        while failed_in_pass:
            failed_in_pass = False
            for loaded in self.list_loaded_modules():
                if loaded.instance is None:
                    continue
                for provider in loaded.instance.REQUIRES:
                    if not self.has_provider_owner(loaded.instance, provider):
                        error = ValueError(
                            f"Module {loaded.name} requires the ids of {provider}, which no module declares")
                        self.fail_module_at_load(loaded, error)
                        failed_in_pass = True
                        break
        modules = []
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None:
                modules.append(loaded.instance)
        sorted_names = set()
        for module in self.sort_by_requires(modules):
            sorted_names.add(module.name)
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and loaded.name not in sorted_names:
                error = ValueError(f"Module {loaded.name} requires ids that come back to it through other modules")
                self.fail_module_at_load(loaded, error)

    def has_provider_owner(self, module: Module, provider: str) -> bool:
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and loaded.name != module.name and provider in loaded.instance.EXTERNAL_KEYS:
                return True
        return False

    def sort_by_requires(self, modules: list[Module]) -> list[Module]:
        # Each module after the ones of the list that declare a provider it requires; between modules that do not need
        # each other, the order they come in. The ones that require each other are left out
        sorted_modules = []
        sorted_names = set()
        waiting = list(modules)
        while waiting:
            ready = self.find_ready_module(waiting, modules, sorted_names)
            if ready is None:
                break
            sorted_modules.append(ready)
            sorted_names.add(ready.name)
            waiting.remove(ready)
        return sorted_modules

    def find_ready_module(self, waiting: list[Module], modules: list[Module], sorted_names: set[str]) -> Module | None:
        # The first one whose owners of what it requires are sorted already
        for module in waiting:
            if self.has_owners_sorted(module, modules, sorted_names):
                return module
        return None

    def has_owners_sorted(self, module: Module, modules: list[Module], sorted_names: set[str]) -> bool:
        for owner in modules:
            if owner.name == module.name or owner.name in sorted_names:
                continue
            for provider in module.REQUIRES:
                if provider in owner.EXTERNAL_KEYS:
                    return False
        return True

    def get_running_meta_modules(self) -> list[Module]:
        # The running modules that add meta, in the order they run
        return self.sort_by_requires(self.get_running_modules_with(ModuleCapability.ADD_META))

    # endregion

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
        # The first loaded module that declares the provider: the name of the provider is in its texts
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and provider in loaded.instance.EXTERNAL_KEYS:
                return loaded.instance
        raise LookupError(f"No module declares the external key {provider}")

    def find_external_id_module(self, provider: str, key_type: str) -> Module:
        # The first loaded module that declares the key type builds and reads its ids, and its texts label it
        if key_type not in self.find_external_key(provider).key_types:
            raise ValueError(f"The external key {provider} has no key type {key_type}")
        for loaded in self.list_loaded_modules():
            if loaded.instance is not None and self.declares_key_type(loaded.instance, provider, key_type):
                return loaded.instance
        raise LookupError(f"No module declares the key type {key_type} of the external key {provider}")

    def declares_key_type(self, module: Module, provider: str, key_type: str) -> bool:
        if provider not in module.EXTERNAL_KEYS:
            return False
        return key_type in module.EXTERNAL_KEYS[provider]["key_types"]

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
        module_type = manifest.get("type", DEFAULT_MODULE_TYPE)
        if module_type not in MODULE_TYPES:
            raise ValueError(f"manifest.toml of {name} has the type {module_type}, not one of {', '.join(MODULE_TYPES)}")
        logger.info(f"Module {name} {instance.version} loaded")
        return LoadedModule(name, instance.version, priority, "loaded", None, instance, module_type)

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

    def find_module_with(self, name: str, capability: ModuleCapability) -> Module | None:
        # The loaded module of that name when it has the capability, running or not
        for module in self.get_modules_with(capability):
            if module.name == name:
                return module
        return None

    def find_running_module_with(self, name: str, capability: ModuleCapability) -> Module | None:
        for module in self.get_running_modules_with(capability):
            if module.name == name:
                return module
        return None

    def find_default_suggest_name(self) -> str | None:
        # The module a radio discovers with until somebody chooses: the first one that suggests songs and downloads sources
        # too, else the first one that suggests. Switched off it is still the default: a radio never changes of module by
        # itself, because another one may download what this one would not
        suggest_modules = self.get_modules_with(ModuleCapability.SUGGEST)
        for module in suggest_modules:
            if module.has_capability(ModuleCapability.DOWNLOAD_SOURCE):
                return module.name
        if suggest_modules:
            return suggest_modules[0].name
        return None

    # region Sources

    def list_download_forms(self) -> list[dict[str, Any]]:
        # Every form of the download modules: its type, the names of the modules that have it, by priority, and its
        # fields. The same form of two modules is there once, and a type with different forms once for each form
        download_forms = []
        for module in self.get_modules_with(ModuleCapability.DOWNLOAD_SOURCE):
            for form in module.list_resources_forms():
                download_form = self.find_same_form(download_forms, form)
                if download_form is None:
                    download_form = {
                        "type": form["type"],
                        "modules": [],
                        "fields": form["fields"],
                    }
                    download_forms.append(download_form)
                download_form["modules"].append(module.name)
        return download_forms

    def find_same_form(self, download_forms: list[dict[str, Any]], form: dict[str, Any]) -> dict[str, Any] | None:
        for download_form in download_forms:
            if download_form["type"] == form["type"] and download_form["fields"] == form["fields"]:
                return download_form
        return None

    def list_source_modules(self, source_type: str) -> list[Module]:
        # The download modules with a form of the type, by priority, running or not
        modules = []
        for module in self.get_modules_with(ModuleCapability.DOWNLOAD_SOURCE):
            if source_type in module.list_source_types():
                modules.append(module)
        return modules

    def is_ref_taken(self, module: Module, source_type: str, ref: dict[str, Any]) -> bool:
        try:
            module.check_ref(source_type, ref)
        except InvalidRefError:
            return False
        return True

    def has_source_module(self, source_type: str, ref: dict[str, Any]) -> bool:
        # Whether a download module takes the source, running or not, as for a source the user adds
        for module in self.list_source_modules(source_type):
            if self.is_ref_taken(module, source_type, ref):
                return True
        return False

    def check_source_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        # One module of the type that takes the ref is enough; when none does the error says why of each
        text_by_module_name = {}
        for module in self.list_source_modules(source_type):
            try:
                module.check_ref(source_type, ref)
                return
            except InvalidRefError as error:
                text_by_module_name[module.name] = str(error)
        if not text_by_module_name:
            raise InvalidRefError(f"No module downloads sources of type {source_type}")
        raise InvalidRefError(self.join_module_errors(text_by_module_name))

    def join_module_errors(self, text_by_module_name: dict[str, str]) -> str:
        # The error of one module as it is; the ones of several, each with its module
        if len(text_by_module_name) == 1:
            return list(text_by_module_name.values())[0]
        lines = []
        for name, error_text in text_by_module_name.items():
            lines.append(f"{name}: {error_text}")
        return "; ".join(lines)

    def choose_stop_error(self, errors: list[Exception]) -> Exception:
        # The error of a download no module finished, of the ones of the modules that could: the first of the best rank
        return min(errors, key=self.rank_stop_error)

    def rank_stop_error(self, error: Exception) -> int:
        # A block first, because it ends by itself; then a failure with retries, then one without them. A module that is
        # switched off comes last: a work does not wait for it when a running one failed
        if isinstance(error, ModuleBlockedError):
            return 0
        if isinstance(error, ModuleOffError):
            return 3
        if isinstance(error, (InvalidRefError, PermanentError)):
            return 2
        return 1

    # endregion

    def find_declared_song_ids(self, songs: list[Song], modules: list[Module]) -> list[int]:
        # The ids of the songs that have an external id of a key type one of the modules declares, in their order
        ids = []
        for song in songs:
            if self.is_song_declared(song, modules):
                ids.append(song.id)
        return ids

    def is_song_declared(self, song: Song, modules: list[Module]) -> bool:
        return self.has_declared_external_id(song.external_ids, modules)

    def has_declared_external_id(self, external_ids: list[SongExternalId], modules: list[Module]) -> bool:
        # Whether one of the external ids, of a song or of a hint, is of a key type one of the modules declares
        for external_id in external_ids:
            for module in modules:
                if self.declares_key_type(module, external_id.provider, external_id.key_type):
                    return True
        return False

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
        # Switching a module on or off, or restarting it, removes its block
        self.blocks.remove_block(loaded.name)
        try:
            async with session_factory() as session:
                context = await ModuleContextBuilder(session).build_context(loaded.instance, CallPurpose.META, None, None)
                await loaded.instance.start_module(context)
        except Exception as error:
            self.mark_module_failed(loaded, "start", error)
            return
        # A start that works clears the error of an earlier one
        loaded.state = "loaded"
        loaded.error = None
        loaded.is_running = True
        logger.info(f"Module {loaded.name} started")

    async def stop_module(self, loaded: LoadedModule) -> None:
        self.blocks.remove_block(loaded.name)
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
