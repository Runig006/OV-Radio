from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from unittest import mock

import httpx

from ov_radio.main import CONFLICT_TEXT, app
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.testing.http_test_case import HttpTestCase


class TestErrorAnswers(HttpTestCase):
    # Only the errors raised for the caller have a status of their own; a bug is a 500, never a 404 or a 422 with its text

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])

    async def test_a_row_that_does_not_exist_is_404(self) -> None:
        response = await self.client.post("/albums/save", json=[{"id": 999999, "name": "Nada"}])
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"], "Album 999999 does not exist")

    async def test_a_new_album_without_a_name_is_422(self) -> None:
        response = await self.client.post("/albums/save", json=[{"year": 1999}])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"], "A new Album needs a name")

    async def test_a_source_no_module_takes_is_422_with_why(self) -> None:
        await self.log_in_with("adder", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        response = await self.client.post("/downloads/add", json={"type": "nobody.test", "ref": {}})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"], "No module downloads sources of type nobody.test")

    async def test_a_bug_is_500_and_its_text_stays_inside(self) -> None:
        # A KeyError is a LookupError: it used to be a 404 that showed it
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        client = httpx.AsyncClient(transport=transport, base_url="http://test/api", cookies=self.client.cookies)
        self.addAsyncCleanup(client.aclose)
        with mock.patch.object(AlbumService, "save", side_effect=KeyError("secret_column")):
            response = await client.post("/albums/save", json=[{"name": "Algo"}])
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret_column", response.text)

    async def test_a_conflict_with_the_database_is_409_with_a_plain_text(self) -> None:
        await self.create_user("taken", [Permission.LIBRARY_VIEW])
        with self.assertLogs("ov_radio.main", level="WARNING") as logs:
            response = await self.client.patch("/auth/me", json={"name": "taken", "current_password": "test password"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"], CONFLICT_TEXT)
        self.assertIn("/api/auth/me", logs.output[0])


if __name__ == "__main__":
    unittest.main()
