from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.models.user import User
from ov_radio.services.auth_service import SESSION_COOKIE_NAME, SESSION_SECONDS, AuthService
from ov_radio.services.crud.user_service import UserService


class AuthController(HttpController):
    PREFIX: str = "auth"

    # Only the login is open; the other routes ask for the session themselves
    PUBLIC: bool = True

    def serialize_user(self, user: User) -> dict[str, Any]:
        # The password hash never leaves the server
        return {
            "id": user.id,
            "name": user.name,
            "permissions": user.permissions,
        }

    def set_session_cookie(self, response: Response, user: User, session: AsyncSession) -> None:
        response.set_cookie(
            SESSION_COOKIE_NAME,
            AuthService(session).make_cookie(user),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="lax",
            secure=get_settings().cookie_secure,
        )

    async def login(
        self,
        request: Request,
        response: Response,
        name: str = Body(),
        password: str = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # An address that failed too many logins waits, whatever it sends now. Behind a proxy the address is the one the
        # proxy forwards
        auth_service = AuthService(session)
        address = request.client.host
        wait_seconds = auth_service.count_login_wait(address)
        if wait_seconds > 0:
            headers = {
                "Retry-After": str(wait_seconds),
            }
            raise HTTPException(status_code=429, detail="Too many failed logins, try again later", headers=headers)
        auth_service.note_login_attempt(address)
        user = await auth_service.login(name, password)
        if user is None:
            raise HTTPException(status_code=401, detail="Wrong name or password")
        auth_service.forget_login_attempt(address)
        self.set_session_cookie(response, user, session)
        return self.serialize_user(user)

    async def logout(self, response: Response, user: User = Depends(current_user)) -> None:
        response.delete_cookie(SESSION_COOKIE_NAME, httponly=True, samesite="lax", secure=get_settings().cookie_secure)

    async def get_me(self, user: User = Depends(current_user)) -> dict[str, Any]:
        return self.serialize_user(user)

    async def update_me(
        self,
        response: Response,
        name: str | None = Body(default=None),
        password: str | None = Body(default=None),
        current_password: str = Body(),
        user: User = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # The profile page asks for the current password; a wrong one is a 403, the session itself is fine
        if not AuthService(session).check_password(user, current_password):
            raise HTTPException(status_code=403, detail="Wrong current password")
        item: dict[str, Any] = {"id": user.id}
        if name is not None:
            item["name"] = name
        if password is not None:
            item["password"] = password
        saved = await UserService(session).save([item])
        # A new password ends every session made before it: this one goes on with a new cookie
        if password is not None:
            self.set_session_cookie(response, saved[0], session)
        return self.serialize_user(saved[0])

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        router.add_api_route("/login", self.login, methods=["POST"], name="login")
        router.add_api_route("/logout", self.logout, methods=["POST"], status_code=204, name="logout")
        router.add_api_route("/me", self.get_me, methods=["GET"], name="me")
        router.add_api_route("/me", self.update_me, methods=["PATCH"], name="update_me")
        return router
