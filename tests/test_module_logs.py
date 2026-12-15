import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# The settings and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db")
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.logs import log_reader  # noqa: E402
from ov_radio.logs.log_files import LogFiles  # noqa: E402
from ov_radio.logs.log_reader import LogReader  # noqa: E402
from ov_radio.modules import get_modules  # noqa: E402
from ov_radio.modules.source.youtube import pot_server  # noqa: E402
from ov_radio.modules.source.youtube.youtube_downloader import YoutubeDownloader  # noqa: E402
from ov_radio.storage import Storage  # noqa: E402

YOUTUBE_LOGGER = "ov_radio.modules.source.youtube"


class ModuleLoggerTest(unittest.TestCase):
    def test_a_module_logs_under_its_kind_and_its_name(self) -> None:
        self.assertEqual(YoutubeDownloader.get_module_logger().name, YOUTUBE_LOGGER)

    def test_the_po_token_server_logs_through_the_youtube_logger(self) -> None:
        self.assertIs(pot_server.logger, YoutubeDownloader.get_module_logger())


class ModuleLogFilesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.storage = Storage(tempfile.mkdtemp(dir=_TEMP.name))
        self.log_files = LogFiles(self.storage, EventHub(present_event), get_modules().get_loaded_modules())
        root: logging.Logger = logging.getLogger()
        previous_level: int = root.level
        self.addCleanup(root.setLevel, previous_level)
        for name in LogFiles.QUIET_LOGGERS:
            self.addCleanup(logging.getLogger(name).setLevel, logging.getLogger(name).level)
        self.log_files.start()
        self.addCleanup(self.log_files.stop)

    def read_file(self, path: Path) -> str:
        return path.read_text(encoding="utf-8")

    async def test_the_youtube_logger_writes_its_own_file_and_the_general_one(self) -> None:
        YoutubeDownloader.get_module_logger().warning("module line")
        module_file: Path = self.storage.logs / "modules" / "youtube.log"
        self.assertIn("WARNING ov_radio.modules.source.youtube: module line", self.read_file(module_file))
        self.assertIn("module line", self.read_file(self.storage.logs / LogFiles.FILE_NAME))

    async def test_the_pot_server_lines_reach_the_youtube_file(self) -> None:
        pot_server.logger.warning("pot line")
        self.assertIn("pot line", self.read_file(self.storage.logs / "modules" / "youtube.log"))

    async def test_what_is_not_a_module_stays_out_of_its_files(self) -> None:
        logging.getLogger("ov_radio.services.other").warning("other line")
        YoutubeDownloader.get_module_logger().warning("module line")
        self.assertNotIn("other line", self.read_file(self.storage.logs / "modules" / "youtube.log"))
        self.assertIn("other line", self.read_file(self.storage.logs / LogFiles.FILE_NAME))

    async def test_the_module_file_is_listed_and_found_by_the_log_api(self) -> None:
        YoutubeDownloader.get_module_logger().warning("module line")
        rotated: Path = self.storage.logs / "modules" / "youtube.log.2026-12-14"
        rotated.write_text("", encoding="utf-8")
        with mock.patch.object(log_reader, "get_storage", return_value=self.storage):
            reader = LogReader()
            names: list[str] = []
            for path in reader.files():
                names.append(path.name)
            self.assertEqual(names, [LogFiles.FILE_NAME, "youtube.log", "youtube.log.2026-12-14"])
            found: Path | None = reader.find("youtube.log")
            self.assertIsNotNone(found)
            entries = reader.entries(found, None, None)
        self.assertEqual(entries[0].logger, YOUTUBE_LOGGER)
        self.assertEqual(entries[0].message, "module line")


if __name__ == "__main__":
    unittest.main()
