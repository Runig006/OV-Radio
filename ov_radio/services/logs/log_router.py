import copy
import logging

from ov_radio.modules.module_log import find_calling_module_name, find_raising_module_name


class LogRouter(logging.Handler):
    # The only handler of the root logger. A record goes to the file of the plugin that wrote it, or to the general
    # file. When the core catches an error of a plugin, the traceback goes to the plugin's file and the general file
    # gets the line alone

    def __init__(self, general_handler: logging.Handler) -> None:
        super().__init__()
        self.general_handler = general_handler
        self.module_handlers: dict[str, logging.Handler] = {}

    def emit(self, record: logging.LogRecord) -> None:
        calling_name = find_calling_module_name()
        if calling_name in self.module_handlers:
            self.module_handlers[calling_name].handle(record)
            return

        raising_name = find_raising_module_name(record)
        if raising_name in self.module_handlers:
            line_record = copy.copy(record)
            line_record.exc_info = None
            line_record.exc_text = None
            line_record.stack_info = None
            self.module_handlers[raising_name].handle(record)
            self.general_handler.handle(line_record)
            return

        self.general_handler.handle(record)
