import ov_radio.testing.test_environment  # noqa: F401

import time
import unittest

from fastapi.routing import APIRoute

from ov_radio.controllers.http import find_http_controllers
from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission, User
from ov_radio.services import auth_service
from ov_radio.services.auth_service import MAXIMUM_FAILED_LOGINS, SESSION_COOKIE_NAME, AuthService
from ov_radio.services.crud.user_service import UserService
from ov_radio.testing.http_test_case import PASSWORD, HttpTestCase

# The routes that only ask for the session: the user's own profile, the texts of the modules, the own accounts and the
# own API keys
SESSION_ONLY_PATHS = {
    "/auth/logout",
    "/auth/me",
    "/modules/texts",
    "/accounts/types",
    "/accounts/list",
    "/accounts/connect",
    "/accounts/delete",
    "/api-keys/list",
    "/api-keys/find",
    "/api-keys/save",
    "/api-keys/delete",
    "/api-keys/create",
    "/api-keys/modules",
}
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

    async def sign_cookie(self, user_id: int, expires_at: int) -> str:
        # A cookie of the user as the app signs it, that expires when the test says
        payload = f"{user_id}.{expires_at}"
        async with session_factory() as session:
            user = await session.get(User, user_id)
            return f"{payload}.{AuthService(session).sign_session(payload, user)}"

    async def fail_logins(self, name: str, count: int) -> None:
        body = {
            "name": name,
            "password": "nope",
        }
        for attempt in range(count):
            response = await self.client.post(LOGIN_PATH, json=body)
            self.assertEqual(response.status_code, 401, msg=response.text)

    async def read_permissions(self, user_id: int) -> list[str]:
        async with session_factory() as session:
            user = await session.get(User, user_id)
        return user.permissions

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
        cookie = await self.sign_cookie(self.listener_id, int(time.time()) - 1)
        self.client.cookies.set(SESSION_COOKIE_NAME, cookie)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_a_cookie_of_a_deleted_user_is_401(self) -> None:
        await self.log_in("listener")
        async with session_factory() as session:
            await UserService(session).delete([self.listener_id])
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_a_new_password_ends_the_sessions_made_before_it(self) -> None:
        await self.log_in("listener")
        item = {
            "id": self.listener_id,
            "password": "new password",
        }
        async with session_factory() as session:
            await UserService(session).save([item])
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_the_cookie_of_a_deleted_user_does_not_open_the_one_that_gets_its_id(self) -> None:
        # SQLite gives the id of the last row, once deleted, to the next one
        await self.log_in("nobody")
        async with session_factory() as session:
            await UserService(session).delete([self.nobody_id])
        heir_id = await self.create_user("heir", list(Permission))
        self.assertEqual(heir_id, self.nobody_id)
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

    # region Failed logins

    async def test_an_address_that_fails_too_many_logins_waits(self) -> None:
        await self.fail_logins("listener", MAXIMUM_FAILED_LOGINS)
        # The right password waits too, and so does any other user of the address
        for name in ("listener", "admin"):
            response = await self.log_in(name)
            self.assertEqual(response.status_code, 429, msg=response.text)
            self.assertGreater(int(response.headers["retry-after"]), 0)
            self.assertNotIn("set-cookie", response.headers)

    async def test_a_login_that_goes_well_neither_counts_nor_clears_the_failed_ones(self) -> None:
        await self.fail_logins("admin", MAXIMUM_FAILED_LOGINS - 1)
        # Getting in as oneself gives no more tries at the password of another
        for attempt in range(MAXIMUM_FAILED_LOGINS):
            self.assertEqual((await self.log_in("listener")).status_code, 200)
        await self.fail_logins("admin", 1)
        self.assertEqual((await self.log_in("listener")).status_code, 429)

    async def test_the_address_logs_in_again_when_its_failed_logins_leave_the_window(self) -> None:
        await self.fail_logins("listener", MAXIMUM_FAILED_LOGINS)
        self.assertEqual((await self.log_in("listener")).status_code, 429)
        # As if the window had gone by since every one of them
        for address, failed_times in auth_service.failed_login_times.items():
            old_times = []
            for failed_at in failed_times:
                old_times.append(failed_at - auth_service.FAILED_LOGIN_WINDOW_SECONDS)
            auth_service.failed_login_times[address] = old_times
        self.assertEqual((await self.log_in("listener")).status_code, 200)
        self.assertEqual(auth_service.failed_login_times, {})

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

    # region The last manager

    async def test_the_last_user_that_manages_users_is_neither_deleted_nor_loses_the_permission(self) -> None:
        await self.log_in("admin")
        body = {
            "ids": [self.admin_id],
        }
        deleted = await self.client.request("DELETE", "/users/delete", json=body)
        self.assertEqual(deleted.status_code, 422, msg=deleted.text)
        item = {
            "id": self.admin_id,
            "permissions": ["library.view"],
        }
        saved = await self.client.post("/users/save", json=[item])
        self.assertEqual(saved.status_code, 422, msg=saved.text)
        async with session_factory() as session:
            user = await session.get(User, self.admin_id)
        self.assertIn("users.manage", user.permissions)

    async def test_a_manager_goes_once_another_user_manages(self) -> None:
        await self.log_in("admin")
        # The same save takes the permissions somebody keeps from the admin and gives them to the listener
        items = [
            {
                "id": self.admin_id,
                "permissions": ["library.view"],
            },
            {
                "id": self.listener_id,
                "permissions": ["library.view", "users.manage", "settings.manage"],
            },
        ]
        saved = await self.client.post("/users/save", json=items)
        self.assertEqual(saved.status_code, 200, msg=saved.text)
        await self.log_in("listener")
        body = {
            "ids": [self.admin_id, self.nobody_id],
        }
        deleted = await self.client.request("DELETE", "/users/delete", json=body)
        self.assertEqual(deleted.status_code, 204, msg=deleted.text)

    async def test_the_last_user_that_manages_the_settings_is_neither_deleted_nor_loses_the_permission(self) -> None:
        # The manager manages the users too: it is the settings that the admin has to keep
        await self.log_in_with("manager", [Permission.USERS_MANAGE])
        body = {
            "ids": [self.admin_id],
        }
        deleted = await self.client.request("DELETE", "/users/delete", json=body)
        self.assertEqual(deleted.status_code, 422, msg=deleted.text)
        self.assertIn("settings.manage", deleted.text)
        item = {
            "id": self.admin_id,
            "permissions": ["users.manage"],
        }
        saved = await self.client.post("/users/save", json=[item])
        self.assertEqual(saved.status_code, 422, msg=saved.text)
        self.assertIn("settings.manage", await self.read_permissions(self.admin_id))

    async def test_the_permissions_of_a_user_are_a_list(self) -> None:
        await self.log_in("admin")
        item = {
            "id": self.listener_id,
            "permissions": "users.manage",
        }
        saved = await self.client.post("/users/save", json=[item])
        self.assertEqual(saved.status_code, 422, msg=saved.text)

    # endregion

    # region Given permissions

    async def test_nobody_gives_a_permission_they_do_not_have_to_themselves_or_to_anybody_else(self) -> None:
        manager_id = await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE])
        # To themselves, to a user there is and to a new one
        items = [
            {
                "id": manager_id,
                "permissions": ["library.view", "users.manage", "settings.manage"],
            },
            {
                "id": self.listener_id,
                "permissions": ["library.view", "settings.manage"],
            },
            {
                "name": "new",
                "password": PASSWORD,
                "permissions": ["settings.manage"],
            },
        ]
        for item in items:
            saved = await self.client.post("/users/save", json=[item])
            self.assertEqual(saved.status_code, 403, msg=saved.text)
        self.assertEqual(await self.read_permissions(manager_id), ["library.view", "users.manage"])
        self.assertEqual(await self.read_permissions(self.listener_id), ["library.view"])
        listed = await self.client.request("QUERY", "/users/list", json={})
        self.assertEqual(len(listed.json()["items"]), 4)

    async def test_a_user_gives_the_permissions_they_have(self) -> None:
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE])
        item = {
            "id": self.nobody_id,
            "permissions": ["library.view", "users.manage"],
        }
        saved = await self.client.post("/users/save", json=[item])
        self.assertEqual(saved.status_code, 200, msg=saved.text)
        self.assertEqual(await self.read_permissions(self.nobody_id), ["library.view", "users.manage"])

    async def test_a_saved_user_keeps_what_it_had_and_what_is_taken_from_it_is_not_given_back(self) -> None:
        # The admin has every permission: a manager that has fewer renames it and takes one from it
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE])
        every_permission = [permission.value for permission in Permission]
        fewer_permissions = []
        for permission in every_permission:
            if permission != "library.add":
                fewer_permissions.append(permission)
        renamed_item = {
            "id": self.admin_id,
            "name": "renamed",
            "permissions": every_permission,
        }
        fewer_item = {
            "id": self.admin_id,
            "permissions": fewer_permissions,
        }
        back_item = {
            "id": self.admin_id,
            "permissions": every_permission,
        }
        renamed = await self.client.post("/users/save", json=[renamed_item])
        self.assertEqual(renamed.status_code, 200, msg=renamed.text)
        taken = await self.client.post("/users/save", json=[fewer_item])
        self.assertEqual(taken.status_code, 200, msg=taken.text)
        given_back = await self.client.post("/users/save", json=[back_item])
        self.assertEqual(given_back.status_code, 403, msg=given_back.text)
        self.assertEqual(await self.read_permissions(self.admin_id), fewer_permissions)

    # endregion

    # region Profile

    async def test_the_password_changes_with_the_current_one(self) -> None:
        await self.log_in("listener")
        body = {"password": "new password", "current_password": PASSWORD}
        self.assertEqual((await self.client.patch("/auth/me", json=body)).status_code, 200)
        self.assertEqual((await self.log_in("listener")).status_code, 401)
        login = await self.client.post(LOGIN_PATH, json={"name": "listener", "password": "new password"})
        self.assertEqual(login.status_code, 200)

    async def test_a_new_password_keeps_this_session_and_ends_the_ones_made_before(self) -> None:
        await self.log_in("listener")
        old_cookie = self.client.cookies[SESSION_COOKIE_NAME]
        body = {
            "password": "new password",
            "current_password": PASSWORD,
        }
        self.assertEqual((await self.client.patch("/auth/me", json=body)).status_code, 200)
        # The answer brought a cookie signed for the new password; the one of before, as any other session has, is over
        self.assertEqual((await self.client.get("/auth/me")).status_code, 200)
        self.assertNotEqual(self.client.cookies[SESSION_COOKIE_NAME], old_cookie)
        self.client.cookies.set(SESSION_COOKIE_NAME, old_cookie)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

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
