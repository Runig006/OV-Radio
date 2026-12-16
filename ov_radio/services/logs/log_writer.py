import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from ov_radio.services.crud.setting_service import SettingService

# Current file, the rotated ones get the date as suffix
LOG_FILE_NAME = "ov-radio.log"

# One line per entry, "|" between fields; the lines of a traceback follow without a time
LOG_FORMAT = "%(asctime)s|%(levelname)s|%(name)s|%(message)s"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

# Defaults, until the settings are read
DEFAULT_LEVEL = "INFO"
DEFAULT_KEEP_DAYS = 14

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class LogWriter:
    # The handler of the root logger that writes <logs_dir>/ov-radio.log, rotated at midnight

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir
        self.handler: TimedRotatingFileHandler | None = None

    async def register_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("logs.level", "select", DEFAULT_LEVEL, {"choices": LEVELS})
        await setting_service.register("logs.keep_days", "int", DEFAULT_KEEP_DAYS, {"min": 1})

    def start(self) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.handler = TimedRotatingFileHandler(
            self.logs_dir / LOG_FILE_NAME,
            when="midnight",
            backupCount=DEFAULT_KEEP_DAYS,
            encoding="utf-8",
        )
        self.handler.setFormatter(logging.Formatter(LOG_FORMAT, TIME_FORMAT))
        root = logging.getLogger()
        root.addHandler(self.handler)
        root.setLevel(DEFAULT_LEVEL)

    def configure(self, level: str, keep_days: int) -> None:
        # The values of the settings, once the database is readable
        logging.getLogger().setLevel(level)
        if self.handler is not None:
            self.handler.backupCount = keep_days

    def stop(self) -> None:
        if self.handler is not None:
            logging.getLogger().removeHandler(self.handler)
            self.handler.close()
            self.handler = None
