import ov_radio.testing.test_environment  # noqa: F401

import unittest

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission
from ov_radio.services.crud.api_key_service import ApiKeyService
from ov_radio.testing.http_test_case import HttpTestCase


class TestApiKeys(HttpTestCase):
    # The routes of the keys; how they are kept is in test_secrets

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.admin_id = await self.log_in_with("admin", [Permission.USERS_MANAGE])

    async def create_key(self, name: str) -> dict:
        response = await self.client.post("/api-keys/create", json={"user_id": self.admin_id, "name": name})
        self.assertEqual(response.status_code, 201, msg=response.text)
        return response.json()

    async def test_create_answers_the_key_only_once(self) -> None:
        answer = await self.create_key("Symfonium")
        self.assertEqual(len(answer["key"]), 64)
        self.assertEqual(answer["api_key"]["name"], "Symfonium")
        body = {
            "filter": {
                "filters": {
                    "user_id": self.admin_id,
                },
            },
        }
        listed = await self.client.request("QUERY", "/api-keys/list", json=body)
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn(answer["key"], listed.text)
        for item in listed.json()["items"]:
            self.assertNotIn("key_hash", item)
            self.assertNotIn("key_encrypted", item)

    async def test_a_key_can_be_renamed_and_deleted(self) -> None:
        answer = await self.create_key("Old")
        key_id = answer["api_key"]["id"]
        renamed = await self.client.post("/api-keys/save", json=[{"id": key_id, "name": "New"}])
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()[0]["name"], "New")
        deleted = await self.client.request("DELETE", "/api-keys/delete", json={"ids": [key_id]})
        self.assertEqual(deleted.status_code, 204)
        async with session_factory() as session:
            self.assertIsNone(await ApiKeyService(session).find_by_key(answer["key"]))

    async def test_a_new_key_never_comes_from_the_client(self) -> None:
        body = [{"user_id": self.admin_id, "name": "x", "key_hash": "0" * 64}]
        self.assertEqual((await self.client.post("/api-keys/save", json=body)).status_code, 422)

    async def test_only_a_user_that_manages_users_makes_keys(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        response = await self.client.post("/api-keys/create", json={"user_id": self.admin_id, "name": "x"})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
