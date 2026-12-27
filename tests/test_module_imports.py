import ov_radio.testing.test_environment  # noqa: F401

import ast
import unittest
from pathlib import Path


# What a module may import from the core: the models, the services of the entities, the modules package, and a few
# more, one entry per line
ALLOWED_IMPORT_PREFIXES = (
    "ov_radio.models.",
    "ov_radio.services.crud.",
    "ov_radio.modules.",
    "ov_radio.casts.searchable",
    "ov_radio.errors.",
    "ov_radio.services.files.backend_builder",
    "ov_radio.services.files.file_service",
    "ov_radio.services.files.image_saver",
    "ov_radio.services.files.song_stream",
    "ov_radio.services.radios.device_hub",
    "ov_radio.services.uploads.upload_store",
    "ov_radio.version",
    "ov_radio.database",
)
DATABASE_MODULE = "ov_radio.database"
DATABASE_ALLOWED_NAMES = ("get_session",)
SKIPPED_FOLDERS = ("bin", "tests")
MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"


def is_core_import(module_path: str) -> bool:
    return module_path == "ov_radio" or module_path.startswith("ov_radio.")


def is_allowed_import(module_path: str) -> bool:
    for prefix in ALLOWED_IMPORT_PREFIXES:
        if module_path.startswith(prefix):
            return True
    return False


def find_module_files() -> list[Path]:
    # Every .py of modules/, but not the ones in a bin or tests folder
    files = []
    for path in sorted(MODULES_DIR.rglob("*.py")):
        folders = path.relative_to(MODULES_DIR).parts[:-1]
        skipped = False
        for folder in folders:
            if folder in SKIPPED_FOLDERS:
                skipped = True
        if not skipped:
            files.append(path)
    return files


def find_core_imports(path: Path) -> list[tuple[str, list[str]]]:
    # The absolute imports of the core as (module path, names); a plain import has no names
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if is_core_import(alias.name):
                    imports.append((alias.name, []))
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
            if is_core_import(node.module):
                names = []
                for alias in node.names:
                    names.append(alias.name)
                imports.append((node.module, names))
    return imports


def find_forbidden_imports(path: Path) -> list[str]:
    # One line per import that a module may not make
    problems = []
    for module_path, names in find_core_imports(path):
        if not is_allowed_import(module_path):
            problems.append(f"{path}: import {module_path}")
            continue
        if module_path == DATABASE_MODULE:
            for name in names:
                if name not in DATABASE_ALLOWED_NAMES:
                    problems.append(f"{path}: from {module_path} import {name}")
    return problems


class TestModuleImports(unittest.TestCase):

    def test_modules_import_only_allowed_core_code(self) -> None:
        problems = []
        for path in find_module_files():
            problems.extend(find_forbidden_imports(path))
        if problems:
            self.fail("Modules import core code they may not use:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
