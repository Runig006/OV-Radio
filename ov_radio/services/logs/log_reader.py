from datetime import datetime
from pathlib import Path
from typing import Any

from ov_radio.services.logs.log_writer import LEVELS, LOG_SUFFIX, TIME_FORMAT

# Fields of a line: time, level, logger, message
FIELD_COUNT = 4


class LogReader:
    # The files of <logs_dir> written by LogWriter, read as entries

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir

    def files(self) -> list[dict[str, Any]]:
        # The current files, the system one and one per module, and the rotated ones, newest first
        found: list[dict[str, Any]] = []
        if not self.logs_dir.is_dir():
            return found
        for path in self.logs_dir.glob(f"*{LOG_SUFFIX}*"):
            stat = path.stat()
            found.append({
                "name": path.name,
                "size": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
        found.sort(key=self.modified_at, reverse=True)
        return found

    def modified_at(self, file: dict[str, Any]) -> str:
        return file["modified_at"]

    def entries(self, name: str, level: str | None, search: str | None) -> list[dict[str, Any]]:
        # Entries of one file, newest first, at the level or above and holding the search; an unknown file is a
        # LookupError, an unknown level a ValueError
        path = None
        for file in self.files():
            if file["name"] == name:
                path = self.logs_dir / name
        if path is None:
            raise LookupError(f"Log file {name} does not exist")
        minimum = 0
        if level is not None:
            if level not in LEVELS:
                raise ValueError(f"Unknown log level {level}")
            minimum = LEVELS.index(level)

        entries: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            fields = line.split("|", FIELD_COUNT - 1)
            if len(fields) == FIELD_COUNT and fields[1] in LEVELS and self.is_time(fields[0]):
                entries.append({"time": fields[0], "level": fields[1], "logger": fields[2], "message": fields[3]})
            elif entries:
                entries[-1]["message"] += "\n" + line

        chosen: list[dict[str, Any]] = []
        for entry in reversed(entries):
            if LEVELS.index(entry["level"]) < minimum:
                continue
            if search and search.lower() not in (entry["logger"] + " " + entry["message"]).lower():
                continue
            chosen.append(entry)
        return chosen

    def is_time(self, text: str) -> bool:
        try:
            datetime.strptime(text, TIME_FORMAT)
        except ValueError:
            return False
        return True
