import logging
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import httpx
from fastapi import FastAPI

# Importing the module controller builds the database engine, which needs these; a real environment keeps its own
os.environ.setdefault("OV_RADIO_DATABASE_URL", "sqlite+aiosqlite:///.openclaw/tmp/v21-test/logs-app.sqlite3")
os.environ.setdefault("OV_RADIO_STORAGE_URLS", '{"local": "file:///unused"}')
os.environ.setdefault("OV_RADIO_WORK_DIR", ".openclaw/tmp/v21-test/work")

from ov_radio.controllers.auth import current_user  # noqa: E402
from ov_radio.controllers.http import log_controller, module_controller  # noqa: E402
from ov_radio.controllers.http.log_controller import LogController  # noqa: E402
from ov_radio.controllers.http.module_controller import ModuleController  # noqa: E402
from ov_radio.logs.log_files import LogFiles  # noqa: E402
from ov_radio.logs.log_formatter import LogFormatter  # noqa: E402
from ov_radio.logs.log_reader import LogReader  # noqa: E402
from ov_radio.modules.base.loaded_module import LoadedModule  # noqa: E402
from tests.auth_support import fake_admin  # noqa: E402

SCRATCH_DIR = Path(".openclaw/tmp/v21-test/logs")
MODULE_LOGGER = "ov_radio.modules.demo"


class LogCase(unittest.TestCase):
    # A scratch logs folder; the root logger and the quiet loggers are put back whatever a test did

    def setUp(self) -> None:
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        self.temp_dir = tempfile.TemporaryDirectory(dir=SCRATCH_DIR)
        self.addCleanup(self.temp_dir.cleanup)
        self.logs_dir = Path(self.temp_dir.name).resolve()

        root = logging.getLogger()
        self.addCleanup(root.setLevel, root.level)
        for name in LogFiles.QUIET_LOGGERS:
            self.addCleanup(logging.getLogger(name).setLevel, logging.getLogger(name).level)

    def start_files(self, module_names: list[str] | None = None, level: str = "INFO", keep_days: int = 14) -> LogFiles:
        if module_names is None:
            module_names = ["demo"]
        log_files = LogFiles(self.logs_dir, module_names, level, keep_days)
        log_files.start()
        self.addCleanup(log_files.stop)
        return log_files

    def read_file(self, path: Path) -> str:
        return path.read_text(encoding="utf-8")


class TestLogFiles(LogCase):
    def test_a_module_line_goes_to_its_file_and_to_the_general_one(self) -> None:
        self.start_files()
        logging.getLogger(MODULE_LOGGER).warning("module line")
        module_text = self.read_file(self.logs_dir / "modules" / "demo.log")
        general_text = self.read_file(self.logs_dir / LogFiles.FILE_NAME)

        self.assertRegex(module_text, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} WARNING ov_radio\.modules\.demo: module line\n$")
        self.assertIn("WARNING ov_radio.modules.demo: module line", general_text)

    def test_a_child_logger_of_the_module_goes_to_its_file(self) -> None:
        self.start_files()
        logging.getLogger(MODULE_LOGGER + ".sub").error("child line")
        self.assertIn("ov_radio.modules.demo.sub: child line", self.read_file(self.logs_dir / "modules" / "demo.log"))

    def test_other_loggers_stay_out_of_the_module_files(self) -> None:
        self.start_files()
        logging.getLogger("ov_radio.services.other").warning("other line")
        logging.getLogger("ov_radio.modules.demonstration").warning("lookalike line")
        logging.getLogger(MODULE_LOGGER).warning("module line")

        module_text = self.read_file(self.logs_dir / "modules" / "demo.log")
        general_text = self.read_file(self.logs_dir / LogFiles.FILE_NAME)
        self.assertNotIn("other line", module_text)
        self.assertNotIn("lookalike line", module_text)
        self.assertIn("other line", general_text)
        self.assertIn("lookalike line", general_text)

    def test_the_level_decides_what_is_written(self) -> None:
        self.start_files(level="WARNING")
        logging.getLogger(MODULE_LOGGER).info("quiet line")
        logging.getLogger(MODULE_LOGGER).warning("loud line")
        text = self.read_file(self.logs_dir / LogFiles.FILE_NAME)
        self.assertNotIn("quiet line", text)
        self.assertIn("loud line", text)

    def test_configure_changes_the_level_and_the_days_kept(self) -> None:
        log_files = self.start_files()
        log_files.configure("ERROR", 3)
        logging.getLogger(MODULE_LOGGER).warning("warning line")
        logging.getLogger(MODULE_LOGGER).error("error line")

        text = self.read_file(self.logs_dir / LogFiles.FILE_NAME)
        self.assertNotIn("warning line", text)
        self.assertIn("error line", text)
        for handler in log_files.handlers:
            self.assertEqual(handler.backupCount, 3)

    def test_a_traceback_is_indented_and_part_of_its_entry(self) -> None:
        self.start_files()
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            logging.getLogger(MODULE_LOGGER).exception("it failed")
        lines = self.read_file(self.logs_dir / "modules" / "demo.log").splitlines()

        self.assertIn("ERROR ov_radio.modules.demo: it failed", lines[0])
        for line in lines[1:]:
            self.assertTrue(line.startswith("    "), line)
        self.assertEqual(lines[-1], "    RuntimeError: boom")

    def test_the_formatter_indents_a_message_over_several_lines(self) -> None:
        record = logging.LogRecord("ov_radio.demo", logging.INFO, "file.py", 1, "first\n2026-12-16 01:00:00 ERROR fake.header: second", None, None)
        lines = LogFormatter().format(record).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1], "    2026-12-16 01:00:00 ERROR fake.header: second")

    def test_the_quiet_loggers_are_quiet_while_running_and_restored_after(self) -> None:
        httpx_logger = logging.getLogger("httpx")
        httpx_logger.setLevel(logging.DEBUG)
        log_files = self.start_files()
        self.assertEqual(httpx_logger.level, logging.WARNING)
        log_files.stop()
        self.assertEqual(httpx_logger.level, logging.DEBUG)

    def test_stop_puts_the_loggers_back(self) -> None:
        root = logging.getLogger()
        handlers_before = list(root.handlers)
        level_before = root.level
        module_logger = logging.getLogger(MODULE_LOGGER)
        module_handlers_before = list(module_logger.handlers)

        log_files = self.start_files()
        self.assertEqual(len(root.handlers), len(handlers_before) + 1)
        log_files.stop()

        self.assertEqual(root.handlers, handlers_before)
        self.assertEqual(root.level, level_before)
        self.assertEqual(module_logger.handlers, module_handlers_before)

    def test_the_folder_is_created_when_missing(self) -> None:
        missing = self.logs_dir / "deep" / "logs"
        log_files = LogFiles(missing, ["demo"])
        log_files.start()
        self.addCleanup(log_files.stop)
        self.assertTrue(missing.is_dir())

    def test_find_module_names_reads_the_folders_with_a_manifest(self) -> None:
        plugins_dir = self.logs_dir / "plugins"
        (plugins_dir / "b_module").mkdir(parents=True)
        (plugins_dir / "b_module" / "manifest.toml").write_text("", encoding="utf-8")
        (plugins_dir / "a_module").mkdir()
        (plugins_dir / "a_module" / "manifest.toml").write_text("", encoding="utf-8")
        (plugins_dir / "no_manifest").mkdir()
        self.assertEqual(LogFiles.find_module_names(plugins_dir), ["a_module", "b_module"])
        self.assertEqual(LogFiles.find_module_names(plugins_dir / "missing"), [])

    def test_the_rotation_names_the_old_file_with_its_day(self) -> None:
        log_files = self.start_files()
        logging.getLogger(MODULE_LOGGER).warning("before midnight")
        for handler in log_files.handlers:
            handler.doRollover()
        logging.getLogger(MODULE_LOGGER).warning("after midnight")

        names = []
        for path in (self.logs_dir / "modules").iterdir():
            names.append(path.name)
        names.sort()
        self.assertEqual(len(names), 2)
        self.assertEqual(names[0], "demo.log")
        self.assertRegex(names[1], r"^demo\.log\.\d{4}-\d{2}-\d{2}$")
        self.assertIn("after midnight", self.read_file(self.logs_dir / "modules" / "demo.log"))
        self.assertIn("before midnight", self.read_file(self.logs_dir / "modules" / names[1]))


class TestLogReader(LogCase):
    def write_log(self, relative_path: str, text: str) -> Path:
        path = self.logs_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_files_are_the_general_one_then_the_modules_with_their_rotations_newest_first(self) -> None:
        self.write_log("ov-radio.log.2026-12-13", "")
        self.write_log("ov-radio.log", "")
        self.write_log("ov-radio.log.2026-12-14", "")
        self.write_log("modules/zeta.log", "")
        self.write_log("modules/demo.log.2026-12-14", "")
        self.write_log("modules/demo.log", "")
        self.write_log("modules/demo.log.2026-12-15", "")
        self.write_log("modules/notes.txt", "")
        self.write_log("other.txt", "")

        files = LogReader(self.logs_dir).files()
        names = []
        for log_file in files:
            names.append(log_file.name)
        self.assertEqual(
            names,
            [
                "ov-radio.log",
                "ov-radio.log.2026-12-14",
                "ov-radio.log.2026-12-13",
                "demo.log",
                "demo.log.2026-12-15",
                "demo.log.2026-12-14",
                "zeta.log",
            ],
        )
        modules = []
        for log_file in files:
            modules.append(log_file.module)
        self.assertEqual(modules, [None, None, None, "demo", "demo", "demo", "zeta"])

    def test_files_of_a_missing_folder_is_empty(self) -> None:
        self.assertEqual(LogReader(self.logs_dir / "missing").files(), [])

    def test_find_only_knows_the_listed_names(self) -> None:
        self.write_log("ov-radio.log", "")
        self.write_log("modules/demo.log", "")
        reader = LogReader(self.logs_dir)

        self.assertEqual(reader.find("demo.log").path, self.logs_dir / "modules" / "demo.log")
        self.assertIsNone(reader.find("missing.log"))
        self.assertIsNone(reader.find("../ov-radio.log"))
        self.assertIsNone(reader.find("modules/demo.log"))
        self.assertIsNone(reader.find(str(self.logs_dir / "ov-radio.log")))

    def test_entries_parse_a_traceback_and_come_newest_first(self) -> None:
        text = (
            "2026-12-16 01:00:00 INFO ov_radio.modules.demo: first\n"
            "2026-12-16 01:00:05 ERROR ov_radio.modules.demo: it failed\n"
            "    Traceback (most recent call last):\n"
            "      File \"demo.py\", line 1, in run\n"
            "    RuntimeError: boom\n"
            "2026-12-16 01:00:09 WARNING ov_radio.other: last\n"
        )
        self.write_log("ov-radio.log", text)
        reader = LogReader(self.logs_dir)
        entries = reader.entries(reader.find("ov-radio.log"), None, None)

        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].message, "last")
        self.assertEqual(entries[0].logger, "ov_radio.other")
        self.assertEqual(entries[1].level, "ERROR")
        self.assertEqual(entries[1].time, datetime(2026, 12, 16, 1, 0, 5))
        self.assertEqual(
            entries[1].message,
            "it failed\nTraceback (most recent call last):\n  File \"demo.py\", line 1, in run\nRuntimeError: boom",
        )
        self.assertEqual(entries[2].message, "first")

    def test_entries_filter_by_minimum_level(self) -> None:
        text = (
            "2026-12-16 01:00:00 DEBUG a: one\n"
            "2026-12-16 01:00:01 INFO a: two\n"
            "2026-12-16 01:00:02 WARNING a: three\n"
            "2026-12-16 01:00:03 ERROR a: four\n"
            "2026-12-16 01:00:04 CRITICAL a: five\n"
        )
        self.write_log("ov-radio.log", text)
        reader = LogReader(self.logs_dir)
        log_file = reader.find("ov-radio.log")

        messages = []
        for entry in reader.entries(log_file, "WARNING", None):
            messages.append(entry.message)
        self.assertEqual(messages, ["five", "four", "three"])
        self.assertEqual(len(reader.entries(log_file, None, None)), 5)
        with self.assertRaises(ValueError):
            reader.entries(log_file, "LOUD", None)

    def test_entries_filter_by_search_in_logger_message_and_traceback(self) -> None:
        text = (
            "2026-12-16 01:00:00 INFO ov_radio.alpha: Hello World\n"
            "2026-12-16 01:00:01 ERROR ov_radio.beta: failed\n"
            "    KeyError: 'needle'\n"
            "2026-12-16 01:00:02 INFO ov_radio.gamma: nothing\n"
        )
        self.write_log("ov-radio.log", text)
        reader = LogReader(self.logs_dir)
        log_file = reader.find("ov-radio.log")

        self.assertEqual(reader.entries(log_file, None, "hello world")[0].logger, "ov_radio.alpha")
        self.assertEqual(reader.entries(log_file, None, "NEEDLE")[0].logger, "ov_radio.beta")
        self.assertEqual(reader.entries(log_file, None, "ov_radio.gamma")[0].message, "nothing")
        self.assertEqual(reader.entries(log_file, None, "absent"), [])

    def test_a_line_that_looks_like_a_header_inside_a_message_stays_in_it(self) -> None:
        self.start_files()
        logging.getLogger(MODULE_LOGGER).warning("one\n2026-12-16 01:00:00 ERROR fake.header: two")
        reader = LogReader(self.logs_dir)
        entries = reader.entries(reader.find("demo.log"), None, None)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].message, "one\n2026-12-16 01:00:00 ERROR fake.header: two")

    def test_problems_count_the_last_day_of_a_module_only(self) -> None:
        now = datetime.now()
        recent = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        old = (now - timedelta(hours=30)).strftime("%Y-%m-%d %H:%M:%S")
        self.write_log(
            "modules/demo.log",
            f"{old} ERROR ov_radio.modules.demo: too old\n"
            f"{recent} WARNING ov_radio.modules.demo: one\n"
            f"{recent} WARNING ov_radio.modules.demo: two\n"
            f"{recent} ERROR ov_radio.modules.demo: three\n"
            f"{recent} CRITICAL ov_radio.modules.demo: four\n"
            f"{recent} INFO ov_radio.modules.demo: fine\n",
        )
        self.write_log("modules/other.log", f"{recent} ERROR ov_radio.modules.other: not mine\n")
        reader = LogReader(self.logs_dir)

        problems = reader.count_problems_last_day("demo")
        self.assertEqual((problems.warnings, problems.errors), (2, 2))
        none = reader.count_problems_last_day("missing")
        self.assertEqual((none.warnings, none.errors), (0, 0))


class TestLogApi(LogCase, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        # The app of the test only has the log controller; it reads the logs folder of the test
        app = FastAPI()
        app.include_router(LogController().build_router())
        app.dependency_overrides[current_user] = fake_admin
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        settings = mock.Mock(logs_dir=str(self.logs_dir))
        patcher = mock.patch.object(log_controller, "get_settings", return_value=settings)
        patcher.start()
        self.addCleanup(patcher.stop)

        # Real lines through the real files
        self.start_files()
        for number in range(5):
            logging.getLogger(MODULE_LOGGER).warning("line %s", number)
        logging.getLogger("ov_radio.services.other").info("other")
        (self.logs_dir / "modules" / "demo.log.2026-12-14").write_text("", encoding="utf-8")

    async def test_files(self) -> None:
        response = await self.client.request("QUERY", "/logs/files")
        self.assertEqual(response.status_code, 200)
        files = response.json()

        names = []
        for item in files:
            names.append(item["name"])
        self.assertEqual(names, ["ov-radio.log", "demo.log", "demo.log.2026-12-14"])
        self.assertIsNone(files[0]["module"])
        self.assertEqual(files[1]["module"], "demo")
        self.assertGreater(files[1]["size"], 0)
        self.assertIn("modified_at", files[1])

    async def test_scroll_pages_newest_first(self) -> None:
        body = {"file": "demo.log", "level": "WARNING", "offset": 1, "limit": 2}
        response = await self.client.request("QUERY", "/logs/scroll", json=body)
        self.assertEqual(response.status_code, 200)
        result = response.json()

        self.assertEqual(result["meta"], {"offset": 1, "limit": 2, "total": 5})
        messages = []
        for entry in result["data"]:
            messages.append(entry["message"])
        self.assertEqual(messages, ["line 3", "line 2"])
        self.assertEqual(sorted(result["data"][0].keys()), ["level", "logger", "message", "time"])
        self.assertEqual(result["data"][0]["logger"], MODULE_LOGGER)
        self.assertEqual(result["data"][0]["level"], "WARNING")

    async def test_scroll_filters_by_level_and_search(self) -> None:
        general = await self.client.request("QUERY", "/logs/scroll", json={"file": "ov-radio.log", "level": "INFO"})
        self.assertEqual(general.json()["meta"]["total"], 6)
        warnings = await self.client.request("QUERY", "/logs/scroll", json={"file": "ov-radio.log", "level": "WARNING"})
        self.assertEqual(warnings.json()["meta"]["total"], 5)
        searched = await self.client.request("QUERY", "/logs/scroll", json={"file": "ov-radio.log", "search": "line 4"})
        self.assertEqual(searched.json()["meta"]["total"], 1)

    async def test_an_unknown_file_is_a_404_and_a_path_never_works(self) -> None:
        for name in ("missing.log", "../ov-radio.log", "modules/demo.log"):
            response = await self.client.request("QUERY", "/logs/scroll", json={"file": name})
            self.assertEqual(response.status_code, 404, name)

    async def test_a_bad_request_is_a_422(self) -> None:
        response = await self.client.request("QUERY", "/logs/scroll", json={"file": "demo.log", "limit": 0})
        self.assertEqual(response.status_code, 422)
        response = await self.client.request("QUERY", "/logs/scroll", json={"limit": 5})
        self.assertEqual(response.status_code, 422)


class TestModuleProblems(LogCase):
    def test_the_module_list_shows_the_problems_of_the_last_day(self) -> None:
        recent = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
        module_file = self.logs_dir / "modules" / "demo.log"
        module_file.parent.mkdir(parents=True)
        module_file.write_text(f"{recent} WARNING ov_radio.modules.demo: careful\n{recent} ERROR ov_radio.modules.demo: broken\n", encoding="utf-8")

        failed = LoadedModule(name="demo", manifest=None, instance=None, context=None, state="error", error="x")
        with mock.patch.object(module_controller, "get_module_registry"):
            serialized = ModuleController().serialize_module(failed, True, LogReader(self.logs_dir))
        self.assertEqual(serialized["problems_24h"], {"warnings": 1, "errors": 1})

        quiet = LoadedModule(name="quiet", manifest=None, instance=None, context=None, state="error", error="x")
        with mock.patch.object(module_controller, "get_module_registry"):
            serialized = ModuleController().serialize_module(quiet, True, LogReader(self.logs_dir))
        self.assertEqual(serialized["problems_24h"], {"warnings": 0, "errors": 0})


if __name__ == "__main__":
    unittest.main()
