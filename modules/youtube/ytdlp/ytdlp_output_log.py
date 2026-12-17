from ov_radio.modules.module_log import LogSeverity, log

# How yt-dlp starts the lines of its problems; the rest of what it says on stderr is debug output
ERROR_PREFIX = "ERROR:"
WARNING_PREFIX = "WARNING:"


class YtdlpOutputLog:
    # What yt-dlp said on stderr, a line per entry, into the log of the module

    def write(self, what: str, stderr: str) -> None:
        for line in stderr.splitlines():
            text = line.strip()
            if not text:
                continue
            if text.startswith(ERROR_PREFIX):
                log(LogSeverity.ERROR, f"{what}: {text}")
            elif text.startswith(WARNING_PREFIX):
                log(LogSeverity.WARNING, f"{what}: {text}")
            else:
                log(LogSeverity.DEBUG, f"{what}: {text}")
