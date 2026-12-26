from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission, User
from ov_radio.modules.access.module_key_access import ModuleKeyAccess

from ..server.mcp_caller import set_caller
from ..server.server_runner import McpServerRunner

MCP_PATH = "/mcp"
BEARER_PREFIX = "Bearer "


def read_bearer_key(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None or not header.startswith(BEARER_PREFIX):
        return None
    return header[len(BEARER_PREFIX):].strip()


def build_unauthorized_response() -> Response:
    headers = {
        "WWW-Authenticate": "Bearer",
    }
    content = {
        "detail": "A valid API key is required as Bearer token",
    }
    return JSONResponse(content, status_code=401, headers=headers)


def build_forbidden_response() -> Response:
    content = {
        "detail": "The user of this API key cannot view the library",
    }
    return JSONResponse(content, status_code=403)


class McpCallResponse(Response):
    # Hands the request to the SDK as it came: the SDK reads the body and writes the answer itself. The caller is set
    # here, in the task of the request, so the tools the SDK runs from it see the user and the session

    def __init__(self, server_runner: McpServerRunner, user: User, session: AsyncSession) -> None:
        super().__init__()
        self.server_runner = server_runner
        self.user = user
        self.session = session

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        set_caller(self.user, self.session)
        await self.server_runner.handle_request(scope, receive, send)


class McpRouter:
    # The one route of the MCP server; api_keys is the key access the core bound to this module

    def __init__(self, api_keys: ModuleKeyAccess, server_runner: McpServerRunner) -> None:
        self.api_keys = api_keys
        self.server_runner = server_runner

    def build_router(self) -> APIRouter:
        router = APIRouter()
        router.add_api_route(MCP_PATH, self.handle_request, methods=["GET", "POST", "DELETE"], name="mcp",
                             include_in_schema=False)
        return router

    async def handle_request(self, request: Request, session: AsyncSession = Depends(get_session)) -> Response:
        if request.method == "GET":
            # Stateless: there is no stream to open, and one would hold its database session for as long as it lives
            headers = {
                "Allow": "POST, DELETE",
            }
            return Response(status_code=405, headers=headers)
        key = read_bearer_key(request)
        if key is None:
            return build_unauthorized_response()
        user = await self.api_keys.find_user(session, key)
        if user is None:
            return build_unauthorized_response()
        if not user.can(Permission.LIBRARY_VIEW):
            return build_forbidden_response()
        return McpCallResponse(self.server_runner, user, session)
