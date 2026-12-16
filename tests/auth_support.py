import httpx
from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.user import Permission, User

TEST_ADMIN_NAME = "test-admin"
TEST_ADMIN_PASSWORD = "test-admin-password"


def all_permissions() -> list[str]:
    permissions: list[str] = []
    for permission in Permission:
        permissions.append(permission.value)
    return permissions


async def create_user(
    session_factory: async_sessionmaker[AsyncSession],
    name: str,
    password: str,
    permissions: list[str],
) -> User:
    # A stored user whose password is the argon2 hash of the given one
    async with session_factory() as session:
        user = User(name=name, password=PasswordHasher().hash(password), permissions=permissions)
        session.add(user)
        await session.commit()
        return user


async def log_in(client: httpx.AsyncClient, name: str, password: str) -> httpx.Response:
    # The real login: the cookie of the answer stays in the client
    return await client.post("/auth/login", json={"name": name, "password": password})


async def log_in_as_admin(client: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]) -> None:
    # A client of the real app that is logged in with a user that has every permission
    await create_user(session_factory, TEST_ADMIN_NAME, TEST_ADMIN_PASSWORD, all_permissions())
    response = await log_in(client, TEST_ADMIN_NAME, TEST_ADMIN_PASSWORD)
    if response.status_code != 200:
        raise AssertionError(f"The test admin could not log in: {response.status_code} {response.text}")


async def fake_admin() -> User:
    # For apps that only have some routers: replaces the dependency that reads the session cookie
    return User(id=1, name=TEST_ADMIN_NAME, password="unused", permissions=all_permissions())
