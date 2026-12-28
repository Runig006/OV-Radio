import hashlib
import hmac
import math
import re
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.user import User
from ov_radio.repositories.user_repository import UserRepository

# Session cookie, name and life in seconds
SESSION_COOKIE_NAME = "ov_radio_session"
SESSION_SECONDS = 30 * 24 * 3600

# A cookie as make_cookie writes it: the id of the user, when it expires and the signature
COOKIE_PATTERN = re.compile(r"([0-9]{1,18})\.([0-9]{1,18})\.([0-9a-f]{64})")

# Failed logins, the most an address makes within the window, in seconds: then it waits until the oldest one leaves it
MAXIMUM_FAILED_LOGINS = 5
FAILED_LOGIN_WINDOW_SECONDS = 15 * 60

# The times of the logins each address failed, oldest first, the addresses in the order they last failed. It lives in the
# memory of the process, and OV-Radio runs one uvicorn process: a restart forgets them
failed_login_times: dict[str, list[float]] = {}


class AuthService:
    # Password check, the signed session cookie, "<user id>.<expires at>.<signature>", and the wait of an address that
    # fails too many logins

    def __init__(self, session: AsyncSession) -> None:
        self.repository = UserRepository(session)
        self.password_hasher = PasswordHasher()

    def check_password(self, user: User, password: str) -> bool:
        # Argon2 hash of the user against the plain password
        try:
            return self.password_hasher.verify(user.password, password)
        except VerificationError:
            return False

    async def login(self, name: str, password: str) -> User | None:
        # The user when name and password match
        user = await self.repository.find_by_name(name)
        if user is None or not self.check_password(user, password):
            return None
        return user

    # region Session cookie

    def sign_session(self, payload: str, user: User) -> str:
        # The hash of the password is signed along with the payload: a new password ends every session made before it,
        # and the cookie of a deleted user opens nothing for a new one that gets its id
        key = get_settings().secret_key.encode()
        message = f"{payload}.{user.password}"
        return hmac.new(key, message.encode(), hashlib.sha256).hexdigest()

    def make_cookie(self, user: User) -> str:
        payload = f"{user.id}.{int(time.time()) + SESSION_SECONDS}"
        return f"{payload}.{self.sign_session(payload, user)}"

    async def read_cookie(self, cookie: str) -> User | None:
        # The user of a cookie that has not expired, signed for the password the user has now
        match = COOKIE_PATTERN.fullmatch(cookie)
        if match is None:
            return None
        user_id, expires_at, signature = match.groups()
        if int(expires_at) < time.time():
            return None
        users = await self.repository.find_models_by_ids([int(user_id)])
        if not users:
            return None
        user = users[0]
        if not hmac.compare_digest(self.sign_session(f"{user_id}.{expires_at}", user), signature):
            return None
        return user

    # endregion

    # region Failed logins

    def count_login_wait(self, address: str) -> int:
        # Seconds the address waits for its next login, 0 when it may log in now
        recent_times = self.list_recent_failed_logins(address)
        if len(recent_times) < MAXIMUM_FAILED_LOGINS:
            return 0
        return math.ceil(recent_times[0] + FAILED_LOGIN_WINDOW_SECONDS - time.monotonic())

    def note_login_attempt(self, address: str) -> None:
        # Every login counts as failed from before its password is looked at, so logins sent at once cannot all get in
        # under the limit. The address goes to the end of the table, which stays in the order of the last failure
        recent_times = self.list_recent_failed_logins(address)
        recent_times.append(time.monotonic())
        failed_login_times.pop(address, None)
        failed_login_times[address] = recent_times
        self.forget_old_addresses()

    def forget_login_attempt(self, address: str) -> None:
        # The login went well and does not count. The failed ones before it stay until they leave the window: a user that
        # gets in does not clear the count of the tries at the password of another
        failed_times = failed_login_times[address]
        failed_times.pop()
        if not failed_times:
            del failed_login_times[address]

    def list_recent_failed_logins(self, address: str) -> list[float]:
        # The times of the logins the address failed within the window, oldest first
        oldest = time.monotonic() - FAILED_LOGIN_WINDOW_SECONDS
        recent_times = []
        for failed_at in failed_login_times.get(address, []):
            if failed_at > oldest:
                recent_times.append(failed_at)
        return recent_times

    def forget_old_addresses(self) -> None:
        # The addresses at the start of the table whose last failure left the window, so the table only holds the ones
        # that failed lately
        oldest = time.monotonic() - FAILED_LOGIN_WINDOW_SECONDS
        old_addresses = []
        for address, failed_times in failed_login_times.items():
            if failed_times[-1] > oldest:
                break
            old_addresses.append(address)
        for address in old_addresses:
            del failed_login_times[address]

    # endregion
