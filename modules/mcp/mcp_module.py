from fastapi import APIRouter

from ov_radio.modules.module import Module

from .controllers.mcp_router import McpRouter
from .server.server_runner import McpServerRunner


class McpModule(Module):
    # MCP server over streamable HTTP at /mcp, with an API key as Bearer token. The core mounts the routers of
    # build_routers, answers 404 while the module is off, and gives self.api_keys bound to this module
    ACCEPTS_API_KEYS: bool = True

    def __init__(self) -> None:
        self.server_runner = McpServerRunner()

    def build_routers(self) -> list[APIRouter]:
        router = McpRouter(self.api_keys, self.server_runner)
        return [router.build_router()]

    async def start_module(self) -> None:
        await self.server_runner.start()

    async def stop_module(self) -> None:
        await self.server_runner.stop()
