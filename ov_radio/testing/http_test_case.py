from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.main import app
from ov_radio.models.user import Permission
from ov_radio.services.auth_service import failed_login_times
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.files.song_stream import download_tickets
from ov_radio.testing.database_test_case import DatabaseTestCase

PASSWORD = "test password"


class HttpTestCase(DatabaseTestCase):
    # The app asked over HTTP without its lifespan: no module is loaded and no worker runs. self.client asks the core
    # under /api and keeps the cookie of the last log_in. Every test starts with no failed logins counted and no download prepared

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        failed_login_times.clear()
        download_tickets.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api")
        self.addAsyncCleanup(self.client.aclose)

    async def create_user(self, name: str, permissions: list[Permission]) -> int:
        values = []
        for permission in permissions:
            values.append(permission.value)
        item = {
            "name": name,
            "password": PASSWORD,
            "permissions": values,
        }
        async with session_factory() as session:
            users = await UserService(session).save([item])
        return users[0].id

    async def log_in(self, name: str) -> httpx.Response:
        return await self.client.post("/auth/login", json={"name": name, "password": PASSWORD})

    async def log_in_with(self, name: str, permissions: list[Permission]) -> int:
        # A new user with the permissions, logged in
        user_id = await self.create_user(name, permissions)
        await self.log_in(name)
        return user_id
