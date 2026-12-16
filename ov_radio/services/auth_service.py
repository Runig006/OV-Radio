import hashlib
import hmac
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.user import User

# Session cookie, name and life in seconds
SESSION_COOKIE_NAME = "ov_radio_session"
SESSION_SECONDS = 30 * 24 * 3600


class AuthService:
    # Password check and the signed session cookie: "<user id>.<expires at>.<signature>"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.password_hasher = PasswordHasher()

    def check_password(self, user: User, password: str) -> bool:
        # Argon2 hash of the user against the plain password
        try:
            return self.password_hasher.verify(user.password, password)
        except VerificationError:
            return False

    async def login(self, name: str, password: str) -> User | None:
        # The user when name and password match
        user = await self.session.scalar(select(User).where(User.name == name))
        if user is None or not self.check_password(user, password):
            return None
        return user

    def sign(self, payload: str) -> str:
        key = get_settings().secret_key.encode()
        return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()

    def make_cookie(self, user: User) -> str:
        payload = f"{user.id}.{int(time.time()) + SESSION_SECONDS}"
        return f"{payload}.{self.sign(payload)}"

    async def read_cookie(self, cookie: str) -> User | None:
        # The user of a well signed cookie that has not expired
        parts = cookie.split(".")
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
            return None
        payload = f"{parts[0]}.{parts[1]}"
        if not hmac.compare_digest(self.sign(payload), parts[2]):
            return None
        if int(parts[1]) < time.time():
            return None
        return await self.session.get(User, int(parts[0]))
