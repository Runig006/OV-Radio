import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The layers under the controllers: what they import must never come from the controllers
LOWER_FOLDERS: list[str] = [
    "services",
    "workers",
    "ingest",
    "enrichment",
    "audio",
    "clients",
    "subsonic",
    "logs",
    "utils",
    "repositories",
    "models",
    "entities",
]
CONTROLLERS: str = "ov_radio.controllers"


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


class LayersTest(unittest.TestCase):

    def test_the_layers_under_the_controllers_never_import_them(self) -> None:
        files: list[Path] = []
        for folder in LOWER_FOLDERS:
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
        # Modules are reached through get_modules(), which finds them by their folders: no other file names one
        packages: dict[str, Path] = {}
        for kind_folder in sorted((ROOT / "ov_radio" / "modules").iterdir()):
            if not kind_folder.is_dir():
                continue
            for module_folder in sorted(kind_folder.iterdir()):
                if (module_folder / "__init__.py").is_file():
                    name: str = "ov_radio.modules.{}.{}".format(kind_folder.name, module_folder.name)
                    packages[name] = module_folder
        # The scan must have found the modules, or the test would pass for nothing
        self.assertIn("ov_radio.modules.source.youtube", packages)
        violations: list[str] = []
        for path in sorted((ROOT / "ov_radio").rglob("*.py")):
            for line, module in imports_of(path):
                for name in packages:
                    if path.is_relative_to(packages[name]):
                        continue
                    if module == name or module.startswith(name + "."):
                        violations.append("{}:{} imports {}".format(path.relative_to(ROOT).as_posix(), line, module))
        self.assertEqual(violations, [])

    def test_the_clients_of_the_metadata_modules_are_used_only_by_them(self) -> None:
        # Nobody else asks AcoustID, Deezer, Wikidata or Wikipedia: they go through the modules; MusicBrainz stays open
        clients: list[str] = [
            "ov_radio.modules.metadata.{0}.{0}_client".format(name) for name in ("acoustid", "deezer", "wikidata", "wikipedia")
        ]
        modules_folder: Path = ROOT / "ov_radio" / "modules"
        violations: list[str] = []
        scanned: int = 0
        for path in sorted((ROOT / "ov_radio").rglob("*.py")):
            if path.is_relative_to(modules_folder):
                continue
            scanned += 1
            for line, module in imports_of(path):
                for client in clients:
                    if module == client or module.startswith(client + "."):
                        violations.append("{}:{} imports {}".format(path.relative_to(ROOT).as_posix(), line, module))
        # The scan must have found the files, or the test would pass for nothing
        self.assertGreater(scanned, 10)
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
