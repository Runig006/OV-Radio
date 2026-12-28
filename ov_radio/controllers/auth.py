from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission, User
from ov_radio.services.auth_service import SESSION_COOKIE_NAME, AuthService
from ov_radio.services.crud.api_key_service import CORE_EXTERNAL_API_KEY, ApiKeyService

# The scheme of the Authorization header that carries an API key; a scheme is read in any case (RFC 9110)
BEARER_SCHEME = "bearer"


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    # User of the session cookie, else the user of the API key of the Bearer header, 401 without either
    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    user = None
    if cookie is not None:
        user = await AuthService(session).read_cookie(cookie)
    authorization = request.headers.get("Authorization")
    if user is None and authorization is not None:
        scheme, _, key = authorization.partition(" ")
        if scheme.lower() == BEARER_SCHEME:
            user = await ApiKeyService(session).find_user_for_module(key, CORE_EXTERNAL_API_KEY)
    if user is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return user


def require_permission(permission: Permission) -> Callable[..., Awaitable[User]]:
    # Dependency that lets in only the users with the permission, 403 for the rest
    async def check(user: User = Depends(current_user)) -> User:
        if not user.can(permission):
            raise HTTPException(status_code=403, detail=f"Missing permission {permission.value}")
        return user

    return check
