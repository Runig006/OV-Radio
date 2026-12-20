from pathlib import Path

from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module_registry import get_module_registry

MANIFEST_NAME = "manifest.toml"
TESTS_FOLDER = "tests"

# The modules already imported in this run, by their folder: a package is imported only once
loaded_by_folder: dict[Path, LoadedModule] = {}


def list_module_folders(modules_dir: Path) -> list[Path]:
    # The folders of modules/ that hold a module and its tests
    folders = []
    for folder in sorted(modules_dir.iterdir()):
        if (folder / MANIFEST_NAME).is_file() and (folder / TESTS_FOLDER).is_dir():
            folders.append(folder)
    return folders


def load_module_folder(folder: Path) -> LoadedModule:
    # The module of a folder imported as the registry does, under ov_radio_loaded_modules, but left out of the registry
    folder = folder.resolve()
    if folder not in loaded_by_folder:
        registry = get_module_registry()
        registry.make_parent_package()
        loaded_by_folder[folder] = registry.load_module(folder, folder / MANIFEST_NAME)
    return loaded_by_folder[folder]


def register_external_keys(folder: Path) -> None:
    # The external keys of a module folder go to the registry, as the registry gives them when it loads the modules
    instance = load_module_folder(folder).instance
    registry = get_module_registry()
    for name, definition in instance.EXTERNAL_KEYS.items():
        registry.external_keys_by_name[name] = ExternalKey(name, definition)
