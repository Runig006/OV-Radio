import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

from ov_radio.services.logs import log_reader  # noqa: E402
from ov_radio.services.logs.log_reader import LogReader  # noqa: E402

FILE_NAME = "ov-radio.log"


def line(message: str, level: str = "INFO", logger: str = "ov_radio.test", second: int = 0) -> str:
    return f"2026-12-10T03:12:{second:02d}|{level}|{logger}|{message}\n"


class TestLogReader(unittest.TestCase):

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.logs_dir = Path(temp.name)
        self.reader = LogReader(self.logs_dir)

    def write(self, text: str, name: str = FILE_NAME) -> Path:
        path = self.logs_dir / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def read_all(self, limit: int, level: str | None = None, search: str | None = None) -> tuple[list[str], int]:
        # Every stretch from the end of the file on; the messages in the order they came, and how many stretches
        messages: list[str] = []
        cursor = None
        stretches = 0
        while True:
            stretches += 1
            self.assertLess(stretches, 500)
            entries, cursor = self.reader.read_entries(FILE_NAME, level, search, cursor, limit)
            for entry in entries:
                messages.append(entry["message"])
            if cursor is None:
                break
        return messages, stretches

    def test_newest_first(self) -> None:
        self.write(line("first", second=1) + line("second", second=2) + line("third", second=3))
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 10)
        self.assertEqual([entry["message"] for entry in entries], ["third", "second", "first"])
        expected_first = {
            "time": "2026-12-10T03:12:03",
            "level": "INFO",
            "logger": "ov_radio.test",
            "message": "third",
        }
        self.assertEqual(entries[0], expected_first)
        self.assertIsNone(cursor)

    def test_traceback_stays_joined_in_order(self) -> None:
        text = (
            line("before", second=1)
            + line("failed", "ERROR", second=2)
            + "Traceback (most recent call last):\n"
            + '  File "x.py", line 1\n'
            + "ValueError: bad\n"
            + line("after", second=3)
        )
        self.write(text)
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 10)
        self.assertEqual([entry["message"] for entry in entries], [
            "after",
            "failed\nTraceback (most recent call last):\n  File \"x.py\", line 1\nValueError: bad",
            "before",
        ])
        self.assertIsNone(cursor)

    def test_level_filter_keeps_that_level_and_above(self) -> None:
        self.write(line("debug", "DEBUG", second=1) + line("info", second=2) + line("warning", "WARNING", second=3) + line("error", "ERROR", second=4))
        entries, cursor = self.reader.read_entries(FILE_NAME, "WARNING", None, None, 10)
        self.assertEqual([entry["message"] for entry in entries], ["error", "warning"])
        entries, cursor = self.reader.read_entries(FILE_NAME, "ERROR", None, None, 10)
        self.assertEqual([entry["message"] for entry in entries], ["error"])
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 10)
        self.assertEqual(len(entries), 4)

    def test_search_ignores_case_and_matches_the_logger(self) -> None:
        self.write(
            line("Found a NEEDLE here", second=1)
            + line("nothing", logger="ov_radio.needle_worker", second=2)
            + line("other", second=3)
        )
        entries, cursor = self.reader.read_entries(FILE_NAME, None, "needle", None, 10)
        self.assertEqual([entry["message"] for entry in entries], ["nothing", "Found a NEEDLE here"])

    def test_stretches_give_every_entry_once_and_end_with_none(self) -> None:
        lines = []
        for number in range(25):
            lines.append(line(f"entry {number:02d}", second=number % 60))
        self.write("".join(lines))
        with patch.object(log_reader, "BLOCK_SIZE", 40):
            messages, stretches = self.read_all(7)
        expected = []
        for number in range(24, -1, -1):
            expected.append(f"entry {number:02d}")
        self.assertEqual(messages, expected)
        self.assertEqual(stretches, 4)

    def test_cursor_is_the_start_of_the_last_entry_given(self) -> None:
        first = line("zero", second=0)
        second = line("one", second=1)
        third = line("two", second=2)
        self.write(first + second + third)
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 1)
        self.assertEqual(entries[0]["message"], "two")
        self.assertEqual(cursor, len((first + second).encode("utf-8")))

    def test_entries_crossing_block_boundaries_decode_whole_characters(self) -> None:
        text = (
            line("ñandú 日本語 ✓ plain", logger="ov_radio.ñ", second=1)
            + "Traceback 日本\n  File \"ñ.py\"\n"
            + line("second 日本 entry", "ERROR", second=2)
            + line("third ñ", "WARNING", second=3)
        )
        self.write(text)
        expected = [
            "third ñ",
            "second 日本 entry",
            "ñandú 日本語 ✓ plain\nTraceback 日本\n  File \"ñ.py\"",
        ]
        for size in range(1, 12):
            with self.subTest(size=size):
                with patch.object(log_reader, "BLOCK_SIZE", size):
                    messages, stretches = self.read_all(2)
                self.assertEqual(messages, expected)

    def test_crlf_files_lose_the_carriage_return(self) -> None:
        text = (
            line("first", second=1).replace("\n", "\r\n")
            + line("failed", "ERROR", second=2).replace("\n", "\r\n")
            + "Traceback\r\n  File \"x.py\"\r\n"
            + line("last", second=3).replace("\n", "\r\n")
        )
        self.write(text)
        with patch.object(log_reader, "BLOCK_SIZE", 13):
            messages, stretches = self.read_all(1)
        self.assertEqual(messages, ["last", "failed\nTraceback\n  File \"x.py\"", "first"])

    def test_lines_appended_between_stretches_neither_repeat_nor_skip(self) -> None:
        lines = []
        for number in range(5):
            lines.append(line(f"old {number}", second=number))
        path = self.write("".join(lines))
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 2)
        self.assertEqual([entry["message"] for entry in entries], ["old 4", "old 3"])
        self.assertEqual(cursor, len("".join(lines[:3]).encode("utf-8")))
        with path.open("ab") as handle:
            handle.write(line("new 5", second=5).encode("utf-8"))
            handle.write(line("new 6", second=6).encode("utf-8"))
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, cursor, 2)
        self.assertEqual([entry["message"] for entry in entries], ["old 2", "old 1"])
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, cursor, 10)
        self.assertEqual([entry["message"] for entry in entries], ["old 0"])
        self.assertIsNone(cursor)
        entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 2)
        self.assertEqual([entry["message"] for entry in entries], ["new 6", "new 5"])

    def test_garbage_before_the_first_entry_is_dropped(self) -> None:
        self.write("garbage|x\nmore garbage\n" + line("first", second=1) + line("second", second=2))
        messages, stretches = self.read_all(10)
        self.assertEqual(messages, ["second", "first"])

    def test_empty_file(self) -> None:
        self.write("")
        self.assertEqual(self.reader.read_entries(FILE_NAME, None, None, None, 10), ([], None))

    def test_cursor_beyond_the_size_is_invalid(self) -> None:
        text = line("only", second=1)
        self.write(text)
        with self.assertRaisesRegex(ValueError, "Invalid cursor"):
            self.reader.read_entries(FILE_NAME, None, None, len(text.encode("utf-8")) + 1, 10)

    def test_unknown_file_and_level(self) -> None:
        self.write(line("only", second=1))
        with self.assertRaises(LookupError):
            self.reader.read_entries("missing.log", None, None, None, 10)
        with self.assertRaisesRegex(ValueError, "Unknown log level"):
            self.reader.read_entries(FILE_NAME, "TRACE", None, None, 10)

    def test_small_first_stretch_of_a_big_file_reads_only_its_tail(self) -> None:
        lines = []
        for number in range(400):
            lines.append(line(f"entry {number:03d} " + "x" * 300, second=number % 60))
        self.write("".join(lines))
        sizes_read: list[int] = []
        original_read_block = LogReader.read_block

        def counting_read_block(reader: LogReader, handle: Any, start: int, size: int) -> bytes:
            sizes_read.append(size)
            return original_read_block(reader, handle, start, size)

        with patch.object(LogReader, "read_block", counting_read_block):
            entries, cursor = self.reader.read_entries(FILE_NAME, None, None, None, 2)
        self.assertEqual([entry["message"] for entry in entries], ["entry 399 " + "x" * 300, "entry 398 " + "x" * 300])
        self.assertIsNotNone(cursor)
        self.assertEqual(len(sizes_read), 1)
        self.assertEqual(sizes_read[0], log_reader.BLOCK_SIZE)


if __name__ == "__main__":
    unittest.main()
