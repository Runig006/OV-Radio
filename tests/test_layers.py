import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The layers under the controllers: what they import must never come from the controllers
LOWER_FOLDERS: list[str] = [
    "casts",
    "modules",
    "services",
    "workers",
    "repositories",
    "models",
]
CONTROLLERS: str = "ov_radio.controllers"
BINARIES_FOLDER: str = "bin"


def imports_of(path: Path) -> list[tuple[int, str]]:
    # Every module the file imports, with its line; a name imported from a package counts as that package's module
    tree: ast.AST = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    # The package the file is in, as dotted parts: ov_radio/services/x.py is in ov_radio.services
    package: list[str] = list(path.relative_to(ROOT).with_suffix("").parts[:-1])
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            # A relative import: one dot is the package of the file, two dots its parent, and so on
            base: list[str] = []
            if node.level > 0:
                base = package[:len(package) - (node.level - 1)]
            module_parts: list[str] = list(base)
            if node.module is not None:
                module_parts.extend(node.module.split("."))
            module: str = ".".join(module_parts)
            found.append((node.lineno, module))
            for alias in node.names:
                found.append((node.lineno, module + "." + alias.name))
    return found


def list_module_files() -> list[Path]:
    # The code of the modules, without the bin/ folder where a module keeps the binaries it downloads
    files: list[Path] = []
    for module_folder in sorted((ROOT / "modules").iterdir()):
        if not module_folder.is_dir():
            continue
        for child in sorted(module_folder.iterdir()):
            if child.name == BINARIES_FOLDER:
                continue
            if child.is_dir():
                files.extend(sorted(child.rglob("*.py")))
            elif child.suffix == ".py":
                files.append(child)
    return files


class LayersTest(unittest.TestCase):

    def test_the_layers_under_the_controllers_never_import_them(self) -> None:
        files: list[Path] = []
        for folder in LOWER_FOLDERS:
            self.assertTrue((ROOT / "ov_radio" / folder).is_dir(), msg=folder)
            files.extend(sorted((ROOT / "ov_radio" / folder).rglob("*.py")))
        # The scan must have found the files, or the test would pass for nothing
        self.assertTrue(files)
        violations: list[str] = []
        for path in files:
            for line, module in imports_of(path):
                if module == CONTROLLERS or module.startswith(CONTROLLERS + "."):
                    violations.append("{}:{} imports {}".format(path.relative_to(ROOT).as_posix(), line, module))
        self.assertEqual(violations, [])

    def test_a_module_package_is_imported_only_by_its_own_folder(self) -> None:
        # Modules are reached through the registry, which imports each folder of modules/ as a package under
        # ov_radio_loaded_modules: no other file names one, neither the core nor its tests nor another module
        packages: dict[str, Path] = {}
        for module_folder in sorted((ROOT / "modules").iterdir()):
            if (module_folder / "manifest.toml").is_file():
                name: str = "ov_radio_loaded_modules.{}".format(module_folder.name)
                packages[name] = module_folder
        # The scan must have found the modules, or the test would pass for nothing
        self.assertIn("ov_radio_loaded_modules.youtube", packages)
        files: list[Path] = sorted((ROOT / "ov_radio").rglob("*.py"))
        files.extend(sorted((ROOT / "tests").rglob("*.py")))
        files.extend(list_module_files())
        violations: list[str] = []
        for path in files:
            for line, module in imports_of(path):
                for name in packages:
                    if path.is_relative_to(packages[name]):
                        continue
                    if module == name or module.startswith(name + "."):
                        violations.append("{}:{} imports {}".format(path.relative_to(ROOT).as_posix(), line, module))
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
