import ov_radio.testing.test_environment  # noqa: F401

import time
import unittest

from fastapi.routing import APIRoute

from ov_radio.controllers.http import find_http_controllers
from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission, User
from ov_radio.services.auth_service import SESSION_COOKIE_NAME, AuthService
from ov_radio.services.crud.user_service import UserService
from ov_radio.testing.http_test_case import PASSWORD, HttpTestCase

# The routes that only ask for the session: the user's own profile, the texts of the modules and the own accounts
SESSION_ONLY_PATHS = {"/auth/logout", "/auth/me", "/modules/texts", "/accounts/types", "/accounts/list", "/accounts/connect",
                      "/accounts/delete"}
LOGIN_PATH = "/auth/login"
# The party of a radio is open to anybody with its link: test_radio_modes tests it, and that nothing else is open
PARTY_PATH_PREFIX = "/party/"


def list_routes() -> list[tuple[str, str]]:
    # Every method and path of the controllers the app mounts, with 1 for the parameters of the path
    routes = []
    for controller_class in find_http_controllers():
        for route in controller_class().build_router().routes:
            if not isinstance(route, APIRoute):
                continue
            path = route.path
            for name in route.param_convertors:
                path = path.replace("{" + name + "}", "1")
            for method in sorted(route.methods):
                routes.append((method, path))
    return routes


class TestAuth(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.admin_id = await self.create_user("admin", list(Permission))
        self.listener_id = await self.create_user("listener", [Permission.LIBRARY_VIEW])
        self.nobody_id = await self.create_user("nobody", [])

    async def sign_cookie(self, payload: str) -> str:
        async with session_factory() as session:
            return f"{payload}.{AuthService(session).sign(payload)}"

    # region Session

    async def test_login_answers_the_user_and_sets_the_cookie(self) -> None:
        response = await self.log_in("listener")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": self.listener_id, "name": "listener", "permissions": ["library.view"]})
        cookie = response.headers["set-cookie"]
        self.assertIn(SESSION_COOKIE_NAME + "=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("samesite=lax", cookie.lower())

    async def test_wrong_password_and_unknown_user_answer_the_same(self) -> None:
        wrong = await self.client.post(LOGIN_PATH, json={"name": "listener", "password": "nope"})
        unknown = await self.client.post(LOGIN_PATH, json={"name": "ghost", "password": PASSWORD})
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(wrong.json(), unknown.json())
        self.assertNotIn("set-cookie", wrong.headers)

    async def test_me_answers_the_user_of_the_cookie(self) -> None:
        await self.log_in("admin")
        response = await self.client.get("/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "admin")

    async def test_me_without_a_cookie_is_401(self) -> None:
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_a_cookie_that_is_garbage_or_tampered_is_401(self) -> None:
        await self.log_in("listener")
        good = self.client.cookies[SESSION_COOKIE_NAME]
        user_id, expires_at, signature = good.split(".")
        tampered = f"{self.admin_id}.{expires_at}.{signature}"
        for cookie in ("garbage", "1.2", "a.b.c", tampered):
            self.client.cookies.set(SESSION_COOKIE_NAME, cookie)
            self.assertEqual((await self.client.get("/auth/me")).status_code, 401, msg=cookie)

    async def test_an_expired_cookie_is_401(self) -> None:
        cookie = await self.sign_cookie(f"{self.listener_id}.{int(time.time()) - 1}")
        self.client.cookies.set(SESSION_COOKIE_NAME, cookie)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_a_cookie_of_a_deleted_user_is_401(self) -> None:
        await self.log_in("listener")
        async with session_factory() as session:
            await UserService(session).delete([self.listener_id])
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_logout_clears_the_cookie(self) -> None:
        await self.log_in("listener")
        response = await self.client.post("/auth/logout")
        self.assertEqual(response.status_code, 204)
        self.assertNotIn(SESSION_COOKIE_NAME, self.client.cookies)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_logout_without_a_session_is_401(self) -> None:
        self.assertEqual((await self.client.post("/auth/logout")).status_code, 401)

    # endregion

    # region Guards

    async def test_every_route_but_the_login_needs_a_session(self) -> None:
        routes = list_routes()
        self.assertGreater(len(routes), 30)
        for method, path in routes:
            if path == LOGIN_PATH or path.startswith(PARTY_PATH_PREFIX):
                continue
            response = await self.client.request(method, path)
            self.assertEqual(response.status_code, 401, msg=f"{method} {path}")

    async def test_a_user_without_permissions_gets_403_everywhere_but_on_themselves(self) -> None:
        await self.log_in("nobody")
        for method, path in list_routes():
            if path == LOGIN_PATH or path in SESSION_ONLY_PATHS or path.startswith(PARTY_PATH_PREFIX):
                continue
            response = await self.client.request(method, path)
            self.assertEqual(response.status_code, 403, msg=f"{method} {path}")

    async def test_a_user_gets_the_routes_of_their_permission_only(self) -> None:
        await self.log_in("listener")
        self.assertEqual((await self.client.request("QUERY", "/songs/list", json={})).status_code, 200)
        self.assertEqual((await self.client.request("QUERY", "/users/list", json={})).status_code, 403)
        self.assertEqual((await self.client.post("/songs/save", json=[])).status_code, 403)

    async def test_no_answer_has_the_password_hash(self) -> None:
        await self.log_in("admin")
        response = await self.client.request("QUERY", "/users/list", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["items"]), 3)
        for item in response.json()["items"]:
            self.assertNotIn("password", item)
        self.assertNotIn("password", (await self.client.get("/auth/me")).json())

    # endregion

    # region Profile

    async def test_the_password_changes_with_the_current_one(self) -> None:
        await self.log_in("listener")
        body = {"password": "new password", "current_password": PASSWORD}
        self.assertEqual((await self.client.patch("/auth/me", json=body)).status_code, 200)
        self.assertEqual((await self.log_in("listener")).status_code, 401)
        login = await self.client.post(LOGIN_PATH, json={"name": "listener", "password": "new password"})
        self.assertEqual(login.status_code, 200)

    async def test_a_wrong_current_password_changes_nothing(self) -> None:
        await self.log_in("listener")
        body = {"name": "renamed", "password": "new password", "current_password": "wrong"}
        response = await self.client.patch("/auth/me", json=body)
        self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.client.get("/auth/me")).json()["name"], "listener")
        self.assertEqual((await self.log_in("listener")).status_code, 200)

    async def test_the_current_password_is_required(self) -> None:
        await self.log_in("listener")
        self.assertEqual((await self.client.patch("/auth/me", json={"name": "renamed"})).status_code, 422)

    async def test_the_name_changes_and_keeps_the_session(self) -> None:
        await self.log_in("listener")
        response = await self.client.patch("/auth/me", json={"name": "renamed", "current_password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.client.get("/auth/me")).json()["name"], "renamed")

    async def test_a_name_that_is_taken_is_409(self) -> None:
        await self.log_in("listener")
        response = await self.client.patch("/auth/me", json={"name": "admin", "current_password": PASSWORD})
        self.assertEqual(response.status_code, 409)

    async def test_the_permissions_never_change_here(self) -> None:
        await self.log_in("listener")
        body = {"permissions": ["users.manage"], "current_password": PASSWORD}
        await self.client.patch("/auth/me", json=body)
        async with session_factory() as session:
            user = await session.get(User, self.listener_id)
        self.assertEqual(user.permissions, ["library.view"])

    # endregion


if __name__ == "__main__":
    unittest.main()
