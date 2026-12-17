import asyncio

from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from .library_server import build_library_server

# The API key guards the route, and the app runs behind its own domain, so the check of localhost hosts is off
TRANSPORT_SECURITY = TransportSecuritySettings(enable_dns_rebinding_protection=False)


class McpServerRunner:
    # The SDK answers through a session manager that has to stay open while the module is on. It is entered and left in
    # a task of its own, because the module starts and stops from different requests, and a manager runs only once,
    # so each start makes a new one. Stateless and JSON: every POST is a whole call, nothing is kept between them

    def __init__(self) -> None:
        self.server: MCPServer = build_library_server()
        self.session_manager: StreamableHTTPSessionManager | None = None
        self.stop_event: asyncio.Event | None = None
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.server.streamable_http_app(stateless_http=True, json_response=True, transport_security=TRANSPORT_SECURITY)
        session_manager = self.server.session_manager
        started_event = asyncio.Event()
        self.stop_event = asyncio.Event()
        self.task = asyncio.create_task(self.run_session_manager(session_manager, started_event))

        # A manager that fails to open ends its task before it says it started; its error is the error of the start
        started_task = asyncio.create_task(started_event.wait())
        await asyncio.wait([self.task, started_task], return_when=asyncio.FIRST_COMPLETED)
        if self.task.done():
            started_task.cancel()
            self.task.result()
        self.session_manager = session_manager

    async def run_session_manager(
        self,
        session_manager: StreamableHTTPSessionManager,
        started_event: asyncio.Event,
    ) -> None:
        async with session_manager.run():
            started_event.set()
            await self.stop_event.wait()

    async def stop(self) -> None:
        self.session_manager = None
        self.stop_event.set()
        await self.task

    async def handle_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.session_manager.handle_request(scope, receive, send)
