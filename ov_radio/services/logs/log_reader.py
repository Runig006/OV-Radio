from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.services.logs.log_writer import LEVELS, LOG_SUFFIX, TIME_FORMAT

# Fields of a line: time, level, logger, message
FIELD_COUNT = 4
# Bytes read at once, going backwards from the cursor
BLOCK_SIZE = 64 * 1024
NEWLINE = b"\n"
CARRIAGE_RETURN = b"\r"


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

    def read_entries(
        self,
        name: str,
        level: str | None,
        search: str | None,
        cursor: int | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], int | None]:
        # Up to <limit> entries before <cursor> (the end of the file when None), newest first, and the cursor of the
        # next stretch; an unknown file is a LookupError, an unknown level or a cursor past the end of the file a
        # ValueError
        path = None
        for file in self.files():
            if file["name"] == name:
                path = self.logs_dir / name
        if path is None:
            raise NotFoundError(f"Log file {name} does not exist")
        minimum = 0
        if level is not None:
            if level not in LEVELS:
                raise InvalidInputError(f"Unknown log level {level}")
            minimum = LEVELS.index(level)
        size = path.stat().st_size
        end = size
        if cursor is not None:
            if cursor > size:
                raise InvalidInputError("Invalid cursor")
            end = cursor

        chosen: list[dict[str, Any]] = []
        # Lines of a traceback seen before their entry, the last line first
        continuation: list[str] = []
        with path.open("rb") as handle:
            for start, text in self.read_lines_backwards(handle, end):
                fields = text.split("|", FIELD_COUNT - 1)
                if not (len(fields) == FIELD_COUNT and fields[1] in LEVELS and self.is_time(fields[0])):
                    continuation.append(text)
                    continue
                message = fields[3]
                for line in reversed(continuation):
                    message += "\n" + line
                continuation = []
                entry = {
                    "time": fields[0],
                    "level": fields[1],
                    "logger": fields[2],
                    "message": message,
                }
                if LEVELS.index(entry["level"]) < minimum:
                    continue
                if search and search.lower() not in (entry["logger"] + " " + entry["message"]).lower():
                    continue
                chosen.append(entry)
                if len(chosen) == limit:
                    return chosen, start if start > 0 else None
        return chosen, None

    def read_lines_backwards(self, handle: BinaryIO, end: int) -> Iterator[tuple[int, str]]:
        # (start byte, text) of the lines before <end>, the last one first; a line is decoded only once whole
        position = end
        # The unfinished line at the front of what was read: its start is not known yet
        carry = b""
        is_first_block = True
        while position > 0:
            block_start = max(0, position - BLOCK_SIZE)
            block = self.read_block(handle, block_start, position - block_start)
            position = block_start
            data = block + carry
            # The newline ending the last line before <end> does not start another line
            if is_first_block and data.endswith(NEWLINE):
                data = data[:-1]
            is_first_block = False
            pieces = data.split(NEWLINE)
            piece_end = block_start + len(data)
            for index in range(len(pieces) - 1, 0, -1):
                piece = pieces[index]
                piece_start = piece_end - len(piece)
                yield piece_start, decode_line(piece)
                piece_end = piece_start - len(NEWLINE)
            carry = pieces[0]
        yield 0, decode_line(carry)

    def read_block(self, handle: BinaryIO, start: int, size: int) -> bytes:
        handle.seek(start)
        return handle.read(size)

    def is_time(self, text: str) -> bool:
        try:
            datetime.strptime(text, TIME_FORMAT)
        except ValueError:
            return False
        return True


def decode_line(piece: bytes) -> str:
    # Files written on Windows end their lines with "\r\n"
    if piece.endswith(CARRIAGE_RETURN):
        piece = piece[:-1]
    return piece.decode("utf-8", errors="replace")
