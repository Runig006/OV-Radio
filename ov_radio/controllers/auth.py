from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission, User
from ov_radio.services.auth_service import SESSION_COOKIE_NAME, AuthService


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    # User of the session cookie, 401 without a valid one
    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    user = None
    if cookie is not None:
        user = await AuthService(session).read_cookie(cookie)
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
