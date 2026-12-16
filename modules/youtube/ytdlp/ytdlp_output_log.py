import logging

logger = logging.getLogger(__name__)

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
                logger.error(f"{what}: {text}")
            elif text.startswith(WARNING_PREFIX):
                logger.warning(f"{what}: {text}")
            else:
                logger.debug(f"{what}: {text}")
