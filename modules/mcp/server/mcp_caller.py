from contextvars import ContextVar

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.user import User

# Who is calling and the session of the call. The router sets them before it hands the request to the SDK; the SDK runs
# the tools in tasks it starts from that request, so they see the same values
caller_user: ContextVar[User] = ContextVar("mcp_caller_user")
caller_session: ContextVar[AsyncSession] = ContextVar("mcp_caller_session")


def set_caller(user: User, session: AsyncSession) -> None:
    caller_user.set(user)
    caller_session.set(session)


def get_caller_user() -> User:
    return caller_user.get()


def get_caller_session() -> AsyncSession:
    return caller_session.get()
