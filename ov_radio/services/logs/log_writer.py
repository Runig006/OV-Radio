import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from ov_radio.modules.module_registry import PARENT_PACKAGE
from ov_radio.services.crud.setting_service import SettingService

# Current file, the rotated ones get the date as suffix
LOG_FILE_NAME = "ov-radio.log"

# Every file of the folder ends like this, before the date of a rotated one
LOG_SUFFIX = ".log"

# One line per entry, "|" between fields; the lines of a traceback follow without a time
LOG_FORMAT = "%(asctime)s|%(levelname)s|%(name)s|%(message)s"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

# Defaults, until the settings are read
DEFAULT_LEVEL = "INFO"
DEFAULT_KEEP_DAYS = 14

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class LogWriter:
    # The handler of the root logger that writes <logs_dir>/ov-radio.log, and one <logs_dir>/<module>.log per module that
    # keeps what the module logs apart; all rotated at midnight

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir
        self.handler: TimedRotatingFileHandler | None = None
        self.module_handlers: dict[str, TimedRotatingFileHandler] = {}
        self.keep_days = DEFAULT_KEEP_DAYS

    async def register_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("logs.level", "select", DEFAULT_LEVEL, {"choices": LEVELS})
        await setting_service.register("logs.keep_days", "int", DEFAULT_KEEP_DAYS, {"min": 1})

    def build_handler(self, file_name: str) -> TimedRotatingFileHandler:
        handler = TimedRotatingFileHandler(
            self.logs_dir / file_name,
            when="midnight",
            backupCount=self.keep_days,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(LOG_FORMAT, TIME_FORMAT))
        return handler

    def start(self) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.handler = self.build_handler(LOG_FILE_NAME)
        root = logging.getLogger()
        root.addHandler(self.handler)
        root.setLevel(DEFAULT_LEVEL)

    def add_module_log(self, module_name: str) -> None:
        # The logger of the module writes only to its file; the level is the one of the root
        handler = self.build_handler(module_name + LOG_SUFFIX)
        module_logger = logging.getLogger(PARENT_PACKAGE + "." + module_name)
        module_logger.addHandler(handler)
        module_logger.propagate = False
        self.module_handlers[module_name] = handler

    def configure(self, level: str, keep_days: int) -> None:
        # The values of the settings, once the database is readable
        logging.getLogger().setLevel(level)
        self.keep_days = keep_days
        if self.handler is not None:
            self.handler.backupCount = keep_days
        for handler in self.module_handlers.values():
            handler.backupCount = keep_days

    def stop(self) -> None:
        for module_name, handler in self.module_handlers.items():
            module_logger = logging.getLogger(PARENT_PACKAGE + "." + module_name)
            module_logger.removeHandler(handler)
            module_logger.propagate = True
            handler.close()
        self.module_handlers = {}
        if self.handler is not None:
            logging.getLogger().removeHandler(self.handler)
            self.handler.close()
            self.handler = None
