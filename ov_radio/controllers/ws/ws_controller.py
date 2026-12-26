import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission, User
from ov_radio.services.auth_service import SESSION_COOKIE_NAME, AuthService
from ov_radio.services.ws.ws_hub import get_ws_hub


class WsController:
    # The WS of the front: what the services changed, only ids; the front reads the rows it shows
    PREFIX: str = "ws"

    async def find_socket_user(self, websocket: WebSocket) -> User | None:
        cookie = websocket.cookies.get(SESSION_COOKIE_NAME)
        if cookie is None:
            return None
        async with session_factory() as session:
            auth_service = AuthService(session)
            return await auth_service.read_cookie(cookie)

    async def serve_socket(self, websocket: WebSocket) -> None:
        # Accepted before the check: a socket closed earlier reaches the browser without its code
        await websocket.accept()
        user = await self.find_socket_user(websocket)
        if user is None or not user.can(Permission.LIBRARY_VIEW):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        hub = get_ws_hub()
        queue = hub.open_queue()
        sender = asyncio.create_task(self.send_messages(websocket, queue))
        try:
            # The front sends nothing, this only ends when it leaves
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.close_queue(queue)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def send_messages(self, websocket: WebSocket, queue: asyncio.Queue) -> None:
        while True:
            await websocket.send_json(await queue.get())

    def build_router(self) -> APIRouter:
        router = APIRouter(tags=[self.PREFIX])
        router.add_api_websocket_route(f"/{self.PREFIX}", self.serve_socket, name="ws")
        return router
