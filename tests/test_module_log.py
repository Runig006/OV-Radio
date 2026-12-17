import asyncio
import json
import logging
import os
import tempfile
import textwrap
import types
import unittest
from pathlib import Path

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

import httpx  # noqa: E402

from ov_radio.modules.module_registry import PARENT_PACKAGE  # noqa: E402
from ov_radio.services.logs.log_router import LogRouter  # noqa: E402
from ov_radio.services.logs.log_writer import LogWriter  # noqa: E402

# What every fake plugin has at the top of its code, as a real plugin has
PLUGIN_IMPORTS = textwrap.dedent("""\
    import asyncio
    import logging

    import httpx

    from ov_radio.modules.module_log import LogSeverity, log, log_exception
    """)

CORE_LOGGER = "ov_radio.core"


class TestModuleLog(unittest.IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp_dir.cleanup)
        self.logs_dir = Path(self.temp_dir.name)

        # Put back what the tests changed on the root logger; added first, so it runs after the writers are stopped
        root = logging.getLogger()
        handlers_before = list(root.handlers)
        self.addCleanup(setattr, root, "handlers", handlers_before)
        self.addCleanup(root.setLevel, root.level)

    def start_writer(self) -> LogWriter:
        writer = LogWriter(self.logs_dir)
        writer.start()
        self.addCleanup(writer.stop)
        writer.add_module_log("alpha")
        writer.add_module_log("beta")
        self.writer = writer
        return writer

    def read_file(self, file_name: str) -> str:
        self.writer.handler.flush()
        for handler in self.writer.router.module_handlers.values():
            handler.flush()
        return (self.logs_dir / file_name).read_text(encoding="utf-8")

    def build_plugin(self, module_name: str, body: str) -> types.ModuleType:
        # The code of a plugin file, run in the namespace of a module named as the files of a plugin are
        plugin = types.ModuleType(PARENT_PACKAGE + "." + module_name + ".main")
        exec(PLUGIN_IMPORTS + textwrap.dedent(body), plugin.__dict__)
        return plugin

    def test_a_plugin_line_goes_only_to_its_file_with_its_severity_and_origin(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def write() -> None:
                log(LogSeverity.WARNING, "plugin line")
            """)
        alpha.write()

        self.assertIn("|WARNING|ov_radio_loaded_modules.alpha.main|plugin line", self.read_file("alpha.log"))
        self.assertNotIn("plugin line", self.read_file("ov-radio.log"))
        self.assertNotIn("plugin line", self.read_file("beta.log"))

    def test_a_line_of_a_library_called_by_a_plugin_goes_to_its_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def library_line() -> None:
                logging.getLogger("httpx").info("library line")
            """)
        alpha.library_line()

        self.assertIn("|INFO|httpx|library line", self.read_file("alpha.log"))
        self.assertNotIn("library line", self.read_file("ov-radio.log"))

    def test_a_function_run_with_exec_and_no_name_still_logs_to_the_plugin_file(self) -> None:
        self.start_writer()
        foreign_namespace = {"logging": logging}
        exec(textwrap.dedent("""\
            def foreign() -> None:
                logging.getLogger("libs").info("foreign line")
            """), foreign_namespace)
        alpha = self.build_plugin("alpha", """
            def call_foreign(foreign) -> None:
                foreign()
            """)
        alpha.call_foreign(foreign_namespace["foreign"])

        self.assertIn("|INFO|libs|foreign line", self.read_file("alpha.log"))
        self.assertNotIn("foreign line", self.read_file("ov-radio.log"))

    async def test_a_real_http_client_of_a_plugin_logs_to_its_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def answer(request: httpx.Request) -> httpx.Response:
                return httpx.Response(200)

            async def call_http() -> None:
                async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                    await client.get("http://test.invalid/page")
            """)
        await alpha.call_http()

        self.assertIn("HTTP Request: GET http://test.invalid/page", self.read_file("alpha.log"))
        self.assertNotIn("HTTP Request", self.read_file("ov-radio.log"))

    async def test_two_plugins_at_once_do_not_mix(self) -> None:
        self.start_writer()
        body = """
            async def steps(name: str) -> None:
                for number in range(3):
                    log(LogSeverity.INFO, f"{name} step {number}")
                    await asyncio.sleep(0)
            """
        alpha = self.build_plugin("alpha", body)
        beta = self.build_plugin("beta", body)
        await asyncio.gather(alpha.steps("alpha"), beta.steps("beta"))

        alpha_text = self.read_file("alpha.log")
        beta_text = self.read_file("beta.log")
        self.assertIn("alpha step 2", alpha_text)
        self.assertNotIn("beta", alpha_text)
        self.assertIn("beta step 2", beta_text)
        self.assertNotIn("alpha", beta_text)

    async def test_what_the_core_logs_between_two_yields_of_a_plugin_goes_to_the_general_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            async def numbers():
                log(LogSeverity.INFO, "plugin before first")
                yield 1
                log(LogSeverity.INFO, "plugin after first")
                yield 2
            """)
        core = logging.getLogger(CORE_LOGGER)
        async for number in alpha.numbers():
            core.info(f"core got {number}")

        alpha_text = self.read_file("alpha.log")
        general_text = self.read_file("ov-radio.log")
        self.assertIn("plugin before first", alpha_text)
        self.assertIn("plugin after first", alpha_text)
        self.assertNotIn("core got", alpha_text)
        self.assertIn("core got 1", general_text)
        self.assertIn("core got 2", general_text)
        self.assertNotIn("plugin", general_text)

    async def test_a_task_created_by_a_plugin_logs_to_its_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            async def spawn() -> None:
                async def child() -> None:
                    log(LogSeverity.INFO, "child line")

                task = asyncio.create_task(child())
                await task
            """)
        await alpha.spawn()

        self.assertIn("child line", self.read_file("alpha.log"))
        self.assertNotIn("child line", self.read_file("ov-radio.log"))

    async def test_a_thread_of_a_plugin_logs_to_its_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def heavy() -> None:
                log(LogSeverity.INFO, "thread line")

            async def run_heavy() -> None:
                await asyncio.to_thread(heavy)
            """)
        await alpha.run_heavy()

        self.assertIn("thread line", self.read_file("alpha.log"))
        self.assertNotIn("thread line", self.read_file("ov-radio.log"))

    def test_an_exception_of_a_plugin_logged_by_the_core_goes_whole_to_its_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def fail() -> None:
                raise RuntimeError("plugin boom")
            """)
        try:
            alpha.fail()
        except RuntimeError:
            logging.getLogger(CORE_LOGGER).exception("core caught the plugin error")

        alpha_text = self.read_file("alpha.log")
        general_text = self.read_file("ov-radio.log")
        self.assertIn("core caught the plugin error", alpha_text)
        self.assertIn("Traceback", alpha_text)
        self.assertIn("RuntimeError: plugin boom", alpha_text)
        self.assertIn("|ERROR|ov_radio.core|core caught the plugin error", general_text)
        self.assertNotIn("Traceback", general_text)
        self.assertNotIn("RuntimeError", general_text)

    def test_log_exception_keeps_the_traceback_in_the_plugin_file(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def fail_logged() -> None:
                try:
                    raise ValueError("inner")
                except ValueError:
                    log_exception("plugin failed")
            """)
        alpha.fail_logged()

        alpha_text = self.read_file("alpha.log")
        self.assertIn("|ERROR|ov_radio_loaded_modules.alpha.main|plugin failed", alpha_text)
        self.assertIn("Traceback", alpha_text)
        self.assertIn("ValueError: inner", alpha_text)
        self.assertNotIn("plugin failed", self.read_file("ov-radio.log"))

    def test_a_core_line_goes_only_to_the_general_file(self) -> None:
        self.start_writer()
        logging.getLogger("ov_radio.services.other").warning("core line")

        self.assertIn("|WARNING|ov_radio.services.other|core line", self.read_file("ov-radio.log"))
        self.assertNotIn("core line", self.read_file("alpha.log"))
        self.assertNotIn("core line", self.read_file("beta.log"))

    def test_a_percent_in_the_text_is_written_as_it_is(self) -> None:
        self.start_writer()
        alpha = self.build_plugin("alpha", """
            def percent() -> None:
                log(LogSeverity.INFO, "100% done %s %d")
            """)
        alpha.percent()

        self.assertIn("100% done %s %d", self.read_file("alpha.log"))

    def test_stop_takes_the_router_off_the_root_logger(self) -> None:
        writer = self.start_writer()
        root = logging.getLogger()
        kinds_running = []
        for handler in root.handlers:
            kinds_running.append(type(handler))
        self.assertIn(LogRouter, kinds_running)

        writer.stop()
        kinds_stopped = []
        for handler in root.handlers:
            kinds_stopped.append(type(handler))
        self.assertNotIn(LogRouter, kinds_stopped)


if __name__ == "__main__":
    unittest.main()
