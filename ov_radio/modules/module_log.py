import logging
import sys
from enum import IntEnum
from types import TracebackType

from ov_radio.modules.module_registry import PARENT_PACKAGE


class LogSeverity(IntEnum):
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40
    CRITICAL = 50


def log(severity: LogSeverity, text: str) -> None:
    # The logger of the module that called, so the record goes to the file of its plugin
    caller_name = sys._getframe(1).f_globals["__name__"]
    logging.getLogger(caller_name).log(severity, "%s", text)


def log_exception(text: str) -> None:
    # Called inside an except: the traceback of the exception being handled goes with the line
    caller_name = sys._getframe(1).f_globals["__name__"]
    logging.getLogger(caller_name).log(LogSeverity.ERROR, "%s", text, exc_info=True)


def read_module_name(package_name: str) -> str | None:
    # The plugin of a name like "ov_radio_loaded_modules.<plugin>.<file>"; None for any other name
    parts = package_name.split(".")
    if len(parts) < 2 or parts[0] != PARENT_PACKAGE:
        return None
    return parts[1]


def find_calling_module_name() -> str | None:
    # The plugin of the nearest frame on the stack that belongs to one; code run with exec may have no __name__
    frame = sys._getframe(0)
    while frame is not None:
        module_name = read_module_name(frame.f_globals.get("__name__", ""))
        if module_name is not None:
            return module_name
        frame = frame.f_back
    return None


def find_raising_module_name(record: logging.LogRecord) -> str | None:
    # The plugin of the deepest frame of the traceback that belongs to one
    if record.exc_info is None:
        return None
    found_name = None
    traceback_entry: TracebackType | None = record.exc_info[2]
    while traceback_entry is not None:
        module_name = read_module_name(traceback_entry.tb_frame.f_globals.get("__name__", ""))
        if module_name is not None:
            found_name = module_name
        traceback_entry = traceback_entry.tb_next
    return found_name
