import ov_radio.testing.test_environment  # noqa: F401

import unittest

import httpx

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

    # region Whose keys

    async def create_key_for(self, user_id: int, name: str) -> httpx.Response:
        body = {
            "user_id": user_id,
            "name": name,
        }
        return await self.client.post("/api-keys/create", json=body)

    async def list_key_names(self, filters: dict) -> list[str]:
        body = {
            "filter": {
                "filters": filters,
            },
        }
        listed = await self.client.request("QUERY", "/api-keys/list", json=body)
        self.assertEqual(listed.status_code, 200, msg=listed.text)
        names = []
        for item in listed.json()["items"]:
            names.append(item["name"])
        return names

    async def test_a_user_without_permissions_makes_and_handles_their_own_keys(self) -> None:
        listener_id = await self.log_in_with("listener", [])
        created = await self.create_key_for(listener_id, "Mine")
        self.assertEqual(created.status_code, 201, msg=created.text)
        key_id = created.json()["api_key"]["id"]
        ids_body = {
            "ids": [key_id],
        }
        found = await self.client.request("QUERY", "/api-keys/find", json=ids_body)
        self.assertEqual(found.status_code, 200, msg=found.text)
        item = {
            "id": key_id,
            "name": "Renamed",
        }
        renamed = await self.client.post("/api-keys/save", json=[item])
        self.assertEqual(renamed.status_code, 200, msg=renamed.text)
        self.assertEqual(renamed.json()[0]["name"], "Renamed")
        deleted = await self.client.request("DELETE", "/api-keys/delete", json=ids_body)
        self.assertEqual(deleted.status_code, 204, msg=deleted.text)
        self.assertEqual(await self.list_key_names({}), [])

    async def test_a_user_lists_only_their_own_keys_whatever_the_filters_ask_for(self) -> None:
        await self.create_key("Of the admin")
        listener_id = await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        created = await self.create_key_for(listener_id, "Of the listener")
        self.assertEqual(created.status_code, 201, msg=created.text)
        admin_filters = {
            "user_id": self.admin_id,
        }
        self.assertEqual(await self.list_key_names({}), ["Of the listener"])
        self.assertEqual(await self.list_key_names(admin_filters), ["Of the listener"])

    async def test_the_keys_of_another_user_need_the_permission_to_manage_users(self) -> None:
        answer = await self.create_key("Of the admin")
        key_id = answer["api_key"]["id"]
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        ids_body = {
            "ids": [key_id],
        }
        item = {
            "id": key_id,
            "name": "Taken",
        }
        made = await self.create_key_for(self.admin_id, "Not mine")
        found = await self.client.request("QUERY", "/api-keys/find", json=ids_body)
        renamed = await self.client.post("/api-keys/save", json=[item])
        deleted = await self.client.request("DELETE", "/api-keys/delete", json=ids_body)
        for response in (made, found, renamed, deleted):
            self.assertEqual(response.status_code, 403, msg=response.text)
        async with session_factory() as session:
            api_key = await ApiKeyService(session).find_by_key(answer["key"])
        self.assertEqual(api_key.name, "Of the admin")

    async def test_a_user_that_manages_users_reaches_the_keys_of_the_others(self) -> None:
        listener_id = await self.create_user("listener", [Permission.LIBRARY_VIEW])
        created = await self.create_key_for(listener_id, "For the listener")
        self.assertEqual(created.status_code, 201, msg=created.text)
        listener_filters = {
            "user_id": listener_id,
        }
        self.assertEqual(await self.list_key_names(listener_filters), ["For the listener"])
        ids_body = {
            "ids": [created.json()["api_key"]["id"]],
        }
        deleted = await self.client.request("DELETE", "/api-keys/delete", json=ids_body)
        self.assertEqual(deleted.status_code, 204, msg=deleted.text)
        self.assertEqual(await self.list_key_names(listener_filters), [])

    # endregion


if __name__ == "__main__":
    unittest.main()
