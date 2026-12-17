from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import argparse
import importlib
import sys
import unittest
from pathlib import Path

from ov_radio.config import get_settings
from ov_radio.modules.module_registry import PARENT_PACKAGE
from ov_radio.testing.module_folders import TESTS_FOLDER, list_module_folders, load_module_folder

# python -m ov_radio.testing [core] [<module>...] [-k <pattern>]: the tests of the core, in tests/, and the ones of each
# module present, in modules/<name>/tests. Without names, all of them
CORE_NAME = "core"
CORE_TESTS_DIR = Path("tests")
TEST_PATTERN = "test_*.py"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ov_radio.testing")
    parser.add_argument("names", nargs="*", help="core and the names of the modules; all of them when none")
    parser.add_argument("-k", dest="patterns", action="append", default=[], help="only the tests whose name has it")
    parser.add_argument("-v", dest="verbosity", action="store_const", const=2, default=1)
    return parser


def add_core_tests(loader: unittest.TestLoader, suite: unittest.TestSuite) -> None:
    suite.addTests(loader.discover(str(CORE_TESTS_DIR), pattern=TEST_PATTERN, top_level_dir="."))


def add_module_tests(loader: unittest.TestLoader, suite: unittest.TestSuite, folder: Path) -> None:
    # Each file is imported as ov_radio_loaded_modules.<name>.tests.<file>: it reaches the code of its module with
    # relative imports
    loaded = load_module_folder(folder)
    for path in sorted((folder / TESTS_FOLDER).glob(TEST_PATTERN)):
        test_module = importlib.import_module(f"{PARENT_PACKAGE}.{loaded.name}.{TESTS_FOLDER}.{path.stem}")
        suite.addTests(loader.loadTestsFromModule(test_module))


def main() -> int:
    arguments = build_parser().parse_args()
    loader = unittest.TestLoader()
    if arguments.patterns:
        patterns = []
        for pattern in arguments.patterns:
            patterns.append(f"*{pattern}*")
        loader.testNamePatterns = patterns
    suite = unittest.TestSuite()
    if not arguments.names or CORE_NAME in arguments.names:
        add_core_tests(loader, suite)
    for folder in list_module_folders(Path(get_settings().modules_dir)):
        if not arguments.names or folder.name in arguments.names:
            add_module_tests(loader, suite, folder)
    result = unittest.TextTestRunner(verbosity=arguments.verbosity).run(suite)
    if result.wasSuccessful():
        return 0
    return 1


sys.exit(main())
