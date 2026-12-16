import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Importing the app builds the database engine, which needs these; a real environment keeps its own
os.environ.setdefault("OV_RADIO_DATABASE_URL", "sqlite+aiosqlite:///.openclaw/tmp/auth-test/import.sqlite3")
os.environ.setdefault("OV_RADIO_STORAGE_URLS", '{"local": "file:///unused"}')
os.environ.setdefault("OV_RADIO_WORK_DIR", ".openclaw/tmp/auth-test/work")

import ov_radio.models  # noqa: E402,F401  (imports every model so the metadata is complete)
from ov_radio.config import get_settings  # noqa: E402
from ov_radio.database import get_session  # noqa: E402
from ov_radio.main import create_app  # noqa: E402
from ov_radio.models.base import Base  # noqa: E402
from ov_radio.models.setting import Setting  # noqa: E402
from ov_radio.models.user import Permission, User  # noqa: E402
from ov_radio.modules.base.loader import get_module_registry  # noqa: E402
from ov_radio.modules.base.settings_definitions import get_setting_definitions  # noqa: E402
from ov_radio.services.auth.login_limiter import MAX_FAILURES, get_login_limiter  # noqa: E402
from ov_radio.services.auth.secret_key import SECRET_KEY_FILE_NAME, get_secret_key  # noqa: E402
from ov_radio.services.auth.session_cookie import SESSION_COOKIE_NAME, encode_session  # noqa: E402
from tests.auth_support import all_permissions, create_user, log_in  # noqa: E402

SCRATCH_DIR = Path(".openclaw/tmp/auth-test/scratch")
ADMIN_PASSWORD = "admin-password"
USER_PASSWORD = "user-password"
HASH_MARK = "$argon2"

# One route of every kind, with the permission it needs: (method, path, body, permission)
ROUTES: list[tuple[str, str, Any, Permission]] = [
    ("QUERY", "/songs/scroll", {}, Permission.LIBRARY_VIEW),
    ("QUERY", "/artists/find", {"ids": []}, Permission.LIBRARY_VIEW),
    ("QUERY", "/albums/scroll", {}, Permission.LIBRARY_VIEW),
    ("QUERY", "/genres/find", {"ids": []}, Permission.LIBRARY_VIEW),
    ("POST", "/songs/save", [], Permission.LIBRARY_MANAGE),
    ("POST", "/albums/save", [], Permission.LIBRARY_MANAGE),
    ("DELETE", "/artists/delete", {"ids": []}, Permission.LIBRARY_MANAGE),
    ("DELETE", "/genres/delete", {"ids": []}, Permission.LIBRARY_MANAGE),
    ("QUERY", "/downloads/types", None, Permission.DOWNLOADS_MANAGE),
    ("POST", "/downloads/add", {"type": "none", "text": "none"}, Permission.DOWNLOADS_MANAGE),
    ("QUERY", "/playlists/scroll", {}, Permission.LIBRARY_VIEW),
    ("POST", "/playlists/save", [], Permission.PLAYLISTS_MANAGE),
    ("DELETE", "/playlists/delete", {"ids": []}, Permission.PLAYLISTS_MANAGE),
    ("POST", "/playlists/sync", {"id": 1}, Permission.PLAYLISTS_MANAGE),
    ("QUERY", "/users/scroll", {}, Permission.USERS_MANAGE),
    ("POST", "/users/save", [], Permission.USERS_MANAGE),
    ("QUERY", "/api-keys/scroll", {}, Permission.USERS_MANAGE),
    ("QUERY", "/settings/scroll", {}, Permission.USERS_MANAGE),
    ("QUERY", "/modules/list", None, Permission.USERS_MANAGE),
    ("QUERY", "/modules/core", None, Permission.USERS_MANAGE),
    ("QUERY", "/logs/files", None, Permission.USERS_MANAGE),
]


class AuthCase(unittest.IsolatedAsyncioTestCase):
    # The real app over a scratch SQLite database with a fixed secret key, an empty plugins folder and scratch work and logs
    # folders. The settings and the registry are cached by the app: they are rebuilt for this environment.

    async def asyncSetUp(self) -> None:
        # Scratch folder inside the project, removed after the engine is disposed
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        self.temp_dir = tempfile.TemporaryDirectory(dir=SCRATCH_DIR)
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name).resolve()
        for name in ("plugins", "work", "logs"):
            (self.root / name).mkdir()

        self.set_environment({"OV_RADIO_SECRET_KEY": "test-secret-key"})

        # Database with the whole schema
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{(self.root / 'test.sqlite3').as_posix()}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.addAsyncCleanup(self.engine.dispose)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        self.admin = await create_user(self.session_factory, "admin", ADMIN_PASSWORD, all_permissions())
        self.client = self.make_client()

    def set_environment(self, variables: dict[str, str]) -> None:
        values = {
            "OV_RADIO_PLUGINS_DIR": str(self.root / "plugins"),
            "OV_RADIO_WORK_DIR": str(self.root / "work"),
            "OV_RADIO_LOGS_DIR": str(self.root / "logs"),
        }
        values.update(variables)
        environment = mock.patch.dict(os.environ, values)
        environment.start()
        self.addCleanup(environment.stop)
        self.reset_caches()
        self.addCleanup(self.reset_caches)

    def reset_caches(self) -> None:
        get_settings.cache_clear()
        get_module_registry.cache_clear()
        get_setting_definitions.cache_clear()
        get_secret_key.cache_clear()
        get_login_limiter.cache_clear()

    def make_client(self, ip: str = "203.0.113.5") -> httpx.AsyncClient:
        # Every client has its own cookie jar and its own IP
        app = create_app()

        async def override_session():
            async with self.session_factory() as session:
                yield session

        app.dependency_overrides[get_session] = override_session
        transport = httpx.ASGITransport(app=app, client=(ip, 5000))
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        self.addAsyncCleanup(client.aclose)
        return client

    async def make_user(self, name: str, permissions: list[str]) -> User:
        return await create_user(self.session_factory, name, USER_PASSWORD, permissions)

    async def login_admin(self, client: httpx.AsyncClient) -> httpx.Response:
        return await log_in(client, "admin", ADMIN_PASSWORD)

    async def send(self, client: httpx.AsyncClient, method: str, path: str, body: Any) -> httpx.Response:
        if body is None:
            return await client.request(method, path)
        return await client.request(method, path, json=body)


class TestLogin(AuthCase):
    async def test_login_answers_the_user_and_sets_the_cookie(self) -> None:
        response = await self.login_admin(self.client)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": self.admin.id, "name": "admin", "permissions": all_permissions()})
        header = response.headers["set-cookie"]
        self.assertIn(f"{SESSION_COOKIE_NAME}=", header)
        self.assertIn("HttpOnly", header)
        self.assertIn("SameSite=lax", header)
        self.assertIn("Max-Age=2592000", header)
        self.assertNotIn("Secure", header)
        self.assertIn(SESSION_COOKIE_NAME, self.client.cookies)

    async def test_the_cookie_is_secure_when_the_env_says_so(self) -> None:
        self.set_environment({"OV_RADIO_COOKIE_SECURE": "true"})
        client = self.make_client()

        response = await self.login_admin(client)

        self.assertEqual(response.status_code, 200)
        self.assertIn("Secure", response.headers["set-cookie"])

    async def test_the_session_days_setting_sets_the_age_of_the_cookie(self) -> None:
        async with self.session_factory() as session:
            session.add(Setting(key="auth.session_days", value=2))
            await session.commit()

        response = await self.login_admin(self.client)

        self.assertIn("Max-Age=172800", response.headers["set-cookie"])

    async def test_wrong_password_and_unknown_user_answer_the_same(self) -> None:
        wrong_password = await log_in(self.client, "admin", "nope")
        unknown_user = await log_in(self.client, "nobody", "nope")

        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(unknown_user.status_code, 401)
        self.assertEqual(wrong_password.json(), unknown_user.json())
        self.assertNotIn("set-cookie", wrong_password.headers)
        self.assertNotIn(SESSION_COOKIE_NAME, self.client.cookies)

    async def test_failures_of_an_ip_are_limited_and_other_ips_are_not_affected(self) -> None:
        for _ in range(MAX_FAILURES):
            response = await log_in(self.client, "admin", "nope")
            self.assertEqual(response.status_code, 401)

        blocked = await self.login_admin(self.client)
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

        other = await self.login_admin(self.make_client("203.0.113.99"))
        self.assertEqual(other.status_code, 200)

    async def test_a_successful_login_clears_the_failures_of_the_ip(self) -> None:
        for _ in range(MAX_FAILURES - 1):
            await log_in(self.client, "admin", "nope")
        self.assertEqual((await self.login_admin(self.client)).status_code, 200)

        for _ in range(MAX_FAILURES - 1):
            response = await log_in(self.client, "admin", "nope")
            self.assertEqual(response.status_code, 401)


class TestSession(AuthCase):
    async def test_me_answers_the_user_of_the_cookie(self) -> None:
        await self.login_admin(self.client)

        response = await self.client.get("/auth/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": self.admin.id, "name": "admin", "permissions": all_permissions()})

    async def test_me_without_a_cookie_is_401(self) -> None:
        response = await self.client.get("/auth/me")

        self.assertEqual(response.status_code, 401)

    async def test_a_cookie_that_is_garbage_or_tampered_is_401(self) -> None:
        await self.login_admin(self.client)
        valid = self.client.cookies[SESSION_COOKIE_NAME]
        payload, _, signature = valid.partition(".")
        forged = encode_session(self.admin.id, "another password hash", 3600)
        forged_payload = forged.partition(".")[0]
        candidates = ["garbage", "a.b", f"{payload}.{signature[::-1]}", f"{forged_payload}.{signature}", ""]

        for candidate in candidates:
            self.client.cookies.clear()
            response = await self.client.get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}={candidate}"})
            self.assertEqual(response.status_code, 401, candidate)

    async def test_an_expired_cookie_is_401(self) -> None:
        expired = encode_session(self.admin.id, self.admin.password, -10)

        response = await self.client.get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}={expired}"})

        self.assertEqual(response.status_code, 401)

    async def test_a_cookie_of_a_deleted_user_is_401(self) -> None:
        user = await self.make_user("temporary", [])
        client = self.make_client()
        await log_in(client, "temporary", USER_PASSWORD)
        self.assertEqual((await client.get("/auth/me")).status_code, 200)

        async with self.session_factory() as session:
            await session.delete(await session.get(User, user.id))
            await session.commit()

        self.assertEqual((await client.get("/auth/me")).status_code, 401)

    async def test_logout_clears_the_cookie(self) -> None:
        await self.login_admin(self.client)

        response = await self.client.post("/auth/logout")

        self.assertEqual(response.status_code, 204)
        self.assertIn(f"{SESSION_COOKIE_NAME}=", response.headers["set-cookie"])
        self.assertNotIn(SESSION_COOKIE_NAME, self.client.cookies)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 401)

    async def test_logout_without_a_session_is_401(self) -> None:
        response = await self.client.post("/auth/logout")

        self.assertEqual(response.status_code, 401)


class TestGuard(AuthCase):
    async def test_every_route_needs_a_session(self) -> None:
        for method, path, body, _ in ROUTES:
            response = await self.send(self.client, method, path, body)
            self.assertEqual(response.status_code, 401, f"{method} {path}")

    async def test_the_openapi_docs_and_the_login_are_open(self) -> None:
        self.assertEqual((await self.client.get("/openapi.json")).status_code, 200)
        self.assertEqual((await self.client.get("/docs")).status_code, 200)
        self.assertEqual((await log_in(self.client, "nobody", "nope")).status_code, 401)

    async def test_every_route_of_the_app_is_guarded(self) -> None:
        # The openapi paths are the reference, so a new route cannot go unguarded: no session is a 401 and a user without
        # permissions a 403, whatever the body (the guard answers before the body is read)
        await self.make_user("without-permissions", [])
        client = self.make_client("203.0.113.50")
        await log_in(client, "without-permissions", USER_PASSWORD)
        openapi = (await self.client.get("/openapi.json")).json()

        checked = 0
        for path, operations in openapi["paths"].items():
            if path.startswith("/auth/"):
                continue
            for method in operations:
                anonymous = await self.client.request(method.upper(), path)
                self.assertEqual(anonymous.status_code, 401, f"{method} {path}")
                without_permissions = await client.request(method.upper(), path)
                self.assertEqual(without_permissions.status_code, 403, f"{method} {path}")
                checked += 1
        self.assertGreaterEqual(checked, len(ROUTES))

    async def test_a_user_gets_only_the_routes_of_their_permission(self) -> None:
        for permission in Permission:
            user = await self.make_user(f"only-{permission.value}", [permission.value])
            client = self.make_client()
            await log_in(client, user.name, USER_PASSWORD)

            for method, path, body, needed in ROUTES:
                response = await self.send(client, method, path, body)
                if needed == permission:
                    self.assertNotIn(response.status_code, (401, 403), f"{permission.value} {method} {path}")
                else:
                    self.assertEqual(response.status_code, 403, f"{permission.value} {method} {path}")

    async def test_a_user_without_permissions_gets_403_everywhere_but_on_themselves(self) -> None:
        await self.make_user("nobody-special", [])
        client = self.make_client()
        await log_in(client, "nobody-special", USER_PASSWORD)

        for method, path, body, _ in ROUTES:
            response = await self.send(client, method, path, body)
            self.assertEqual(response.status_code, 403, f"{method} {path}")
        self.assertEqual((await client.get("/auth/me")).status_code, 200)

    async def test_the_admin_gets_every_route(self) -> None:
        await self.login_admin(self.client)

        for method, path, body, _ in ROUTES:
            response = await self.send(self.client, method, path, body)
            self.assertNotIn(response.status_code, (401, 403), f"{method} {path}")


class TestProfile(AuthCase):
    async def test_the_password_changes_with_the_current_one_and_old_sessions_stop_working(self) -> None:
        other_client = self.make_client("203.0.113.7")
        await self.login_admin(self.client)
        await self.login_admin(other_client)
        old_cookie = self.client.cookies[SESSION_COOKIE_NAME]

        response = await self.client.patch("/auth/me", json={"password": "new-password", "current_password": ADMIN_PASSWORD})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "admin")
        self.assertEqual((await other_client.get("/auth/me")).status_code, 401)
        replay = await self.make_client("203.0.113.8").get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}={old_cookie}"})
        self.assertEqual(replay.status_code, 401)
        # The session that changed the password gets a new cookie and goes on
        self.assertNotEqual(self.client.cookies[SESSION_COOKIE_NAME], old_cookie)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 200)
        # The new password works and the old one does not
        self.assertEqual((await log_in(self.make_client("203.0.113.9"), "admin", "new-password")).status_code, 200)
        self.assertEqual((await log_in(self.make_client("203.0.113.10"), "admin", ADMIN_PASSWORD)).status_code, 401)

    async def test_a_wrong_current_password_changes_nothing(self) -> None:
        await self.login_admin(self.client)

        response = await self.client.patch("/auth/me", json={"name": "renamed", "password": "x", "current_password": "wrong"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.client.get("/auth/me")).json()["name"], "admin")
        self.assertEqual((await log_in(self.make_client("203.0.113.9"), "admin", ADMIN_PASSWORD)).status_code, 200)

    async def test_the_current_password_is_required(self) -> None:
        await self.login_admin(self.client)

        response = await self.client.patch("/auth/me", json={"password": "x"})

        self.assertEqual(response.status_code, 422)

    async def test_the_name_changes_and_keeps_the_session(self) -> None:
        await self.login_admin(self.client)

        response = await self.client.patch("/auth/me", json={"name": "renamed", "current_password": ADMIN_PASSWORD})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "renamed")
        self.assertEqual((await self.client.get("/auth/me")).json()["name"], "renamed")

    async def test_a_name_that_is_taken_is_409(self) -> None:
        await self.make_user("taken", [])
        await self.login_admin(self.client)

        response = await self.client.patch("/auth/me", json={"name": "taken", "current_password": ADMIN_PASSWORD})

        self.assertEqual(response.status_code, 409)

    async def test_the_permissions_never_change_here(self) -> None:
        user = await self.make_user("limited", [Permission.LIBRARY_VIEW.value])
        client = self.make_client()
        await log_in(client, "limited", USER_PASSWORD)

        response = await client.patch(
            "/auth/me",
            json={"permissions": all_permissions(), "name": "limited", "current_password": USER_PASSWORD},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["permissions"], [Permission.LIBRARY_VIEW.value])
        async with self.session_factory() as session:
            stored = await session.scalar(select(User).where(User.id == user.id))
        self.assertEqual(stored.permissions, [Permission.LIBRARY_VIEW.value])

    async def test_an_admin_changing_a_password_of_the_users_screen_ends_the_sessions_of_that_user(self) -> None:
        user = await self.make_user("victim", [Permission.LIBRARY_VIEW.value])
        victim = self.make_client("203.0.113.20")
        await log_in(victim, "victim", USER_PASSWORD)
        await self.login_admin(self.client)

        response = await self.client.post("/users/save", json=[{"id": user.id, "password": "reset-by-admin"}])

        self.assertEqual(response.status_code, 200)
        self.assertEqual((await victim.get("/auth/me")).status_code, 401)
        self.assertEqual((await self.client.get("/auth/me")).status_code, 200)


class TestHashNeverLeaves(AuthCase):
    async def test_no_answer_has_the_password_hash(self) -> None:
        await self.login_admin(self.client)
        answers = [
            await log_in(self.make_client("203.0.113.30"), "admin", ADMIN_PASSWORD),
            await self.client.get("/auth/me"),
            await self.client.patch("/auth/me", json={"name": "admin", "current_password": ADMIN_PASSWORD}),
            await self.client.request("QUERY", "/users/scroll", json={}),
            await self.client.request("QUERY", "/users/find", json={"ids": [self.admin.id]}),
            await self.client.post("/users/save", json=[{"id": self.admin.id, "name": "admin"}]),
            await self.client.post("/users/save", json=[{"name": "created", "password": "created-password", "permissions": []}]),
            await self.client.post("/users/save", json=[{"name": "created", "password": "dup"}]),
        ]

        for response in answers:
            self.assertNotIn(HASH_MARK, response.text)
            self.assertNotIn("password", response.text.replace("current_password", ""))

        users = (await self.client.request("QUERY", "/users/scroll", json={})).json()["items"]
        for user in users:
            self.assertNotIn("password", user)


class TestSecretKey(AuthCase):
    async def test_the_key_of_the_env_is_used(self) -> None:
        self.assertEqual(get_secret_key(), b"test-secret-key")
        self.assertFalse((self.root / "work" / SECRET_KEY_FILE_NAME).exists())

    async def test_without_env_the_key_is_generated_once_and_kept(self) -> None:
        with mock.patch.dict(os.environ):
            del os.environ["OV_RADIO_SECRET_KEY"]
            self.reset_caches()
            key_path = self.root / "work" / SECRET_KEY_FILE_NAME
            self.assertFalse(key_path.exists())

            first = get_secret_key()
            self.assertTrue(key_path.exists())
            self.assertEqual(key_path.read_text(encoding="ascii").encode("ascii"), first)
            self.assertEqual(len(first), 64)

            # A new process reads the same key
            get_secret_key.cache_clear()
            self.assertEqual(get_secret_key(), first)

    async def test_cookies_signed_with_another_key_are_401(self) -> None:
        await self.login_admin(self.client)
        cookie = self.client.cookies[SESSION_COOKIE_NAME]

        self.set_environment({"OV_RADIO_SECRET_KEY": "another-key"})
        other_app_client = self.make_client("203.0.113.40")
        response = await other_app_client.get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}={cookie}"})

        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
