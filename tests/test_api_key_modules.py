from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import hashlib
import unittest

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.api_key_service import CORE_EXTERNAL_API_KEY, ApiKeyService
from ov_radio.testing.http_test_case import HttpTestCase


class KeyModule(Module):
    ACCEPTS_API_KEYS = True


class PlainModule(Module):
    pass


def make_token(key: str, salt: str) -> str:
    return hashlib.md5((key + salt).encode("utf-8")).hexdigest()


def make_bearer_headers(key: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + key,
    }


class TestApiKeyModules(HttpTestCase):
    # A key opens only the modules its user switched on for it, and only modules that take keys

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.subsonic = self.add_module("subsonic", KeyModule())
        self.mcp = self.add_module("mcp", KeyModule())
        youtube = self.add_module("youtube", PlainModule())
        for loaded in (self.subsonic, self.mcp, youtube):
            await get_module_registry().start_module(loaded)
        self.admin_id = await self.log_in_with("admin", [Permission.SETTINGS_MANAGE, Permission.LIBRARY_VIEW])

    async def create_key(self, modules: list[str]) -> str:
        body = {
            "user_id": self.admin_id,
            "name": "Symfonium",
            "modules": modules,
        }
        response = await self.client.post("/api-keys/create", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["api_key"]["modules"], modules)
        return response.json()["key"]

    async def find_user_id(self, module: Module, key: str) -> int | None:
        async with session_factory() as session:
            user = await module.api_keys.find_user(session, key)
        if user is None:
            return None
        return user.id

    async def test_a_key_opens_only_its_modules(self) -> None:
        key = await self.create_key(["subsonic"])
        self.assertEqual(await self.find_user_id(self.subsonic.instance, key), self.admin_id)
        self.assertIsNone(await self.find_user_id(self.mcp.instance, key))

    async def test_a_new_key_opens_nothing(self) -> None:
        key = await self.create_key([])
        self.assertIsNone(await self.find_user_id(self.subsonic.instance, key))

    async def test_the_token_is_checked_by_the_core(self) -> None:
        key = await self.create_key(["subsonic"])
        async with session_factory() as session:
            found = await self.subsonic.instance.api_keys.find_user_by_token(session, "admin", make_token(key, "s4lt"),
                                                                             "s4lt")
            wrong = await self.subsonic.instance.api_keys.find_user_by_token(session, "admin", make_token(key, "x"),
                                                                             "s4lt")
            other_module = await self.mcp.instance.api_keys.find_user_by_token(session, "admin",
                                                                               make_token(key, "s4lt"), "s4lt")
        self.assertEqual(found.id, self.admin_id)
        self.assertIsNone(wrong)
        self.assertIsNone(other_module)

    async def test_switching_a_module_on_later(self) -> None:
        key = await self.create_key([])
        async with session_factory() as session:
            api_key = await ApiKeyService(session).find_by_key(key)
        item = {
            "id": api_key.id,
            "modules": ["mcp"],
        }
        response = await self.client.post("/api-keys/save", json=[item])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(await self.find_user_id(self.mcp.instance, key), self.admin_id)

    async def test_a_module_without_keys_cannot_be_switched_on(self) -> None:
        body = {
            "user_id": self.admin_id,
            "name": "x",
            "modules": ["youtube"],
        }
        response = await self.client.post("/api-keys/create", json=body)
        self.assertEqual(response.status_code, 422)
        body["modules"] = ["nope"]
        response = await self.client.post("/api-keys/create", json=body)
        self.assertEqual(response.status_code, 422)

    async def test_the_module_list_says_which_take_keys(self) -> None:
        response = await self.client.request("QUERY", "/modules/list", json={})
        accepts_by_name = {}
        for module in response.json():
            accepts_by_name[module["name"]] = module["accepts_api_keys"]
        self.assertTrue(accepts_by_name["subsonic"])
        self.assertFalse(accepts_by_name["youtube"])

    async def test_a_user_who_only_views_the_library_reads_the_texts_but_not_the_module_list(self) -> None:
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])
        texts = await self.client.request("QUERY", "/modules/texts", json={})
        self.assertEqual(texts.status_code, 200, texts.text)
        modules = await self.client.request("QUERY", "/modules/list", json={})
        self.assertEqual(modules.status_code, 403, modules.text)

    async def test_every_user_reads_the_modules_that_take_keys_and_whether_they_run(self) -> None:
        await get_module_registry().stop_module(self.mcp)
        await self.log_in_with("viewer", [])
        response = await self.client.request("QUERY", "/api-keys/modules", json={})
        self.assertEqual(response.status_code, 200, response.text)
        expected = [
            {
                "name": CORE_EXTERNAL_API_KEY,
                "is_running": True,
            },
            {
                "name": "mcp",
                "is_running": False,
            },
            {
                "name": "subsonic",
                "is_running": True,
            },
        ]
        self.assertEqual(response.json(), expected)

    async def test_a_key_of_the_core_api_opens_a_core_route_without_the_cookie(self) -> None:
        key = await self.create_key([CORE_EXTERNAL_API_KEY])
        self.client.cookies.clear()
        response = await self.client.get("/auth/me", headers=make_bearer_headers(key))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], self.admin_id)

    async def test_the_bearer_scheme_is_read_in_any_case(self) -> None:
        key = await self.create_key([CORE_EXTERNAL_API_KEY])
        self.client.cookies.clear()
        headers = {
            "Authorization": "bearer " + key,
        }
        response = await self.client.get("/auth/me", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)

    async def test_a_key_without_the_core_api_is_401(self) -> None:
        key = await self.create_key(["subsonic"])
        self.client.cookies.clear()
        response = await self.client.get("/auth/me", headers=make_bearer_headers(key))
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["detail"], "Not logged in")

    async def test_an_unknown_key_is_401(self) -> None:
        self.client.cookies.clear()
        response = await self.client.get("/auth/me", headers=make_bearer_headers("0" * 64))
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["detail"], "Not logged in")

    async def test_the_core_api_can_be_switched_on_in_a_saved_key(self) -> None:
        key = await self.create_key([])
        async with session_factory() as session:
            api_key = await ApiKeyService(session).find_by_key(key)
        item = {
            "id": api_key.id,
            "modules": [CORE_EXTERNAL_API_KEY],
        }
        saved = await self.client.post("/api-keys/save", json=[item])
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()[0]["modules"], [CORE_EXTERNAL_API_KEY])
        self.client.cookies.clear()
        response = await self.client.get("/auth/me", headers=make_bearer_headers(key))
        self.assertEqual(response.status_code, 200, response.text)

    async def test_a_key_of_the_core_api_has_the_permissions_of_its_user(self) -> None:
        admin_key = await self.create_key([CORE_EXTERNAL_API_KEY])
        viewer_id = await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])
        body = {
            "user_id": viewer_id,
            "name": "Own front",
            "modules": [CORE_EXTERNAL_API_KEY],
        }
        created = await self.client.post("/api-keys/create", json=body)
        self.assertEqual(created.status_code, 201, created.text)
        viewer_key = created.json()["key"]
        self.client.cookies.clear()
        viewer_headers = make_bearer_headers(viewer_key)
        admin_headers = make_bearer_headers(admin_key)
        denied = await self.client.request("QUERY", "/modules/list", json={}, headers=viewer_headers)
        self.assertEqual(denied.status_code, 403, denied.text)
        allowed = await self.client.request("QUERY", "/modules/list", json={}, headers=admin_headers)
        self.assertEqual(allowed.status_code, 200, allowed.text)


if __name__ == "__main__":
    unittest.main()
