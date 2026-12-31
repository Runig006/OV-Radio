from fastapi import APIRouter

from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext

from .controllers.mcp_router import McpRouter
from .server.server_runner import McpServerRunner


class McpModule(Module):
    # MCP server over streamable HTTP at /mcp, with an API key as Bearer token
    ACCEPTS_API_KEYS: bool = True

    def __init__(self) -> None:
        self.server_runner = McpServerRunner()

    # region Module

    def build_routers(self) -> list[APIRouter]:
        router = McpRouter(self.api_keys, self.server_runner)
        return [router.build_router()]

    async def start_module(self, context: ModuleContext) -> None:
        await self.server_runner.start()

    async def stop_module(self) -> None:
        await self.server_runner.stop()

    # endregion
