from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.models.user import User
from ov_radio.services.auth.auth_service import AuthService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.auth.invalid_credentials_error import InvalidCredentialsError
from ov_radio.services.auth.login_limiter import get_login_limiter
from ov_radio.services.auth.session_cookie import SECONDS_PER_DAY, SESSION_COOKIE_NAME, encode_session


class AuthController(HttpController):
    PREFIX: str = "auth"

    # Only the login is open; the other routes of the controller ask for the session themselves
    PUBLIC: bool = True

    # region Serialization

    def serialize_user(self, user: User) -> dict[str, Any]:
        # The password hash never leaves the server
        return {"id": user.id, "name": user.name, "permissions": user.permissions}

    async def set_session_cookie(self, response: Response, user: User, session: AsyncSession) -> None:
        max_age = await SettingService(session).get_value("auth.session_days") * SECONDS_PER_DAY
        response.set_cookie(
            SESSION_COOKIE_NAME,
            encode_session(user.id, user.password, max_age),
            max_age=max_age,
            httponly=True,
            samesite="lax",
            secure=get_settings().cookie_secure,
        )

    # endregion

    # region Endpoints

    async def login(
        self,
        request: Request,
        response: Response,
        name: str = Body(),
        password: str = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # Failures are counted per IP; unknown user and wrong password answer the same
        limiter = get_login_limiter()
        ip = request.client.host
        retry_after = limiter.retry_after(ip)
        if retry_after > 0:
            raise HTTPException(
                status_code=429,
                detail="Too many failed attempts, try again later",
                headers={"Retry-After": str(retry_after)},
            )
        try:
            user = await AuthService(session).login(name, password)
        except InvalidCredentialsError as error:
            limiter.record_failure(ip)
            raise HTTPException(status_code=401, detail=str(error)) from error

        limiter.reset(ip)
        await self.set_session_cookie(response, user, session)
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
        # A wrong current password is a 403, not a 401: the session itself is fine. The new password invalidates the old
        # cookies, so this answer brings a new one.
        try:
            updated = await AuthService(session).update_profile(user, name, password, current_password)
        except InvalidCredentialsError as error:
            raise HTTPException(status_code=403, detail="Wrong current password") from error
        await self.set_session_cookie(response, updated, session)
        return self.serialize_user(updated)

    # endregion

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        router.add_api_route("/login", self.login, methods=["POST"], name="login")
        router.add_api_route("/logout", self.logout, methods=["POST"], status_code=204, name="logout")
        router.add_api_route("/me", self.get_me, methods=["GET"], name="me")
        router.add_api_route("/me", self.update_me, methods=["PATCH"], name="update_me")
        return router
