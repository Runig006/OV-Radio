from ov_radio.testing.test_environment import TEMP_DIR

import os
import subprocess
import sys
import unittest

# The migrations run as the operator runs them, with alembic, on a database of their own
DATABASE_PATH = TEMP_DIR / "migrations.db"


def run_alembic(arguments: list[str]) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    environment["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + DATABASE_PATH.as_posix()
    command = [sys.executable, "-m", "alembic"]
    command.extend(arguments)
    return subprocess.run(command, env=environment, capture_output=True, text=True)


class TestMigrations(unittest.TestCase):

    def assert_alembic(self, arguments: list[str]) -> str:
        result = run_alembic(arguments)
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_every_migration_upgrades_and_downgrades_and_the_models_match(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "head"])
        self.assertIn("No new upgrade operations detected", self.assert_alembic(["check"]))
        self.assert_alembic(["downgrade", "base"])
        self.assert_alembic(["upgrade", "head"])

    def test_there_is_one_head(self) -> None:
        heads = self.assert_alembic(["heads"]).strip().splitlines()
        self.assertEqual(len(heads), 1, msg=heads)


if __name__ == "__main__":
    unittest.main()
