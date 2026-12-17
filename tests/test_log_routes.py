from ov_radio.testing.test_environment import TEMP_DIR

import shutil
import unittest

from ov_radio.models.user import Permission
from ov_radio.testing.http_test_case import HttpTestCase

# The logs folder of the test environment
LOGS_DIR = TEMP_DIR / "logs"


def line(message: str, level: str, second: int) -> str:
    return f"2026-12-10T03:12:{second:02d}|{level}|ov_radio.test|{message}\n"


class TestLogRoutes(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("admin", [Permission.USERS_MANAGE])
        shutil.rmtree(LOGS_DIR, ignore_errors=True)
        LOGS_DIR.mkdir(parents=True)
        text = line("first", "INFO", 1) + line("broken", "ERROR", 2) + line("third", "WARNING", 3)
        (LOGS_DIR / "ov-radio.log").write_text(text, encoding="utf-8")
        (LOGS_DIR / "youtube.log").write_text(line("module", "INFO", 4), encoding="utf-8")

    async def scroll(self, body: dict) -> dict:
        response = await self.client.request("QUERY", "/logs/scroll", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()

    def list_messages(self, answer: dict) -> list[str]:
        messages = []
        for entry in answer["items"]:
            messages.append(entry["message"])
        return messages

    async def test_the_files_are_listed(self) -> None:
        response = await self.client.request("QUERY", "/logs/files")
        self.assertEqual(response.status_code, 200)
        names = []
        for file in response.json():
            names.append(file["name"])
        self.assertIn("ov-radio.log", names)
        self.assertIn("youtube.log", names)

    async def test_the_entries_come_newest_first_in_stretches(self) -> None:
        first = await self.scroll({"file": "ov-radio.log", "limit": 2})
        self.assertEqual(self.list_messages(first), ["third", "broken"])
        rest = await self.scroll({"file": "ov-radio.log", "limit": 2, "cursor": first["next_cursor"]})
        self.assertEqual(self.list_messages(rest), ["first"])
        self.assertIsNone(rest["next_cursor"])

    async def test_level_and_search_filter_the_entries(self) -> None:
        self.assertEqual(self.list_messages(await self.scroll({"file": "ov-radio.log", "level": "WARNING"})),
                         ["third", "broken"])
        self.assertEqual(self.list_messages(await self.scroll({"file": "ov-radio.log", "search": "BROK"})), ["broken"])

    async def test_an_unknown_file_or_a_path_is_never_read(self) -> None:
        for name in ("missing.log", "../ov-radio.log", "..\\ov-radio.log"):
            response = await self.client.request("QUERY", "/logs/scroll", json={"file": name})
            self.assertIn(response.status_code, (404, 422), msg=name)


if __name__ == "__main__":
    unittest.main()
