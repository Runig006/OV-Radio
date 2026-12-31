import asyncio
from typing import Any

from pychromecast import Chromecast, get_chromecast_from_cast_info
from pychromecast.controllers import BaseController
from pychromecast.generated.cast_channel_pb2 import CastMessage
from pychromecast.models import CastInfo
from zeroconf import Zeroconf

from ov_radio.modules.module_log import LogSeverity, log

# The namespace the Sendspin Cast receiver app talks on
NAMESPACE = "urn:x-cast:sendspin"

# Seconds the device has to answer each step of getting it ready, and to let go
CONNECT_TIMEOUT_SECONDS = 10
LAUNCH_TIMEOUT_SECONDS = 10
IDENTITY_TIMEOUT_SECONDS = 10
QUIT_TIMEOUT_SECONDS = 10
DISCONNECT_TIMEOUT_SECONDS = 5


class CastReceiver(BaseController):
    # One Google Cast device that can run the Sendspin receiver app. It opens the connection to the device, launches the
    # app, asks it who it is and tells it where the server is; the app then connects to the server by itself. pychromecast
    # works with threads: what blocks runs in a thread, and what its thread hears is handed to the loop. A pychromecast
    # connection cannot be reopened, so every connect_receiver after a disconnect_receiver makes a new one

    def __init__(self, cast_info: CastInfo, zeroconf: Zeroconf, app_id: str) -> None:
        super().__init__(NAMESPACE, app_id)
        self.cast_info = cast_info
        self.zeroconf = zeroconf
        self.loop = asyncio.get_running_loop()
        self.chromecast: Chromecast | None = None

        # Where the device listens and what it is called
        self.host = cast_info.host
        self.port = cast_info.port
        self.name = cast_info.friendly_name

        # The Cast app launched on the device
        self.app_id = app_id

        # The answer the app owes to the last identify, and the last error it reported, so a repeated one is logged once
        self.identity_future: asyncio.Future[tuple[str, str]] | None = None
        self.last_error_message: str | None = None

    @property
    def is_connected(self) -> bool:
        return self.chromecast is not None

    # region Connection

    async def connect_receiver(self) -> None:
        # Opens the connection to the device and waits until it answers; one that is open already stays
        if self.chromecast is not None:
            return
        self.chromecast = await asyncio.to_thread(get_chromecast_from_cast_info, self.cast_info, self.zeroconf)
        self.chromecast.register_handler(self)
        await asyncio.to_thread(self.chromecast.start)
        await asyncio.to_thread(self.chromecast.wait, CONNECT_TIMEOUT_SECONDS)

    async def disconnect_receiver(self) -> None:
        # The connection ends, with the app left running on the device
        if self.chromecast is None:
            return
        chromecast = self.chromecast
        self.chromecast = None
        await asyncio.to_thread(chromecast.disconnect, DISCONNECT_TIMEOUT_SECONDS)

    # endregion

    # region The app

    async def launch_receiver_app(self) -> None:
        # Launched again even when it runs, so its client id and pairing token are the ones of a new start
        await asyncio.to_thread(
            self.chromecast.start_app, self.app_id, force_launch=True, timeout=LAUNCH_TIMEOUT_SECONDS
        )

    async def quit_receiver_app(self) -> None:
        await asyncio.to_thread(self.chromecast.quit_app, QUIT_TIMEOUT_SECONDS)

    async def request_receiver_identity(self) -> tuple[str, str]:
        # The client id the app connects to the server with, which changes on every launch, and its secret pairing token
        self.identity_future = self.loop.create_future()
        identify = {
            "type": "identify",
        }
        self.send_message(identify)
        return await asyncio.wait_for(self.identity_future, IDENTITY_TIMEOUT_SECONDS)

    def send_receiver_config(self, server_url: str, player_name: str) -> None:
        config = {
            "type": "config",
            "serverUrl": server_url,
            "playerName": player_name,
        }
        self.send_message(config)

    # endregion

    # region Messages of the app, which come in the thread of pychromecast

    def receive_message(self, message: CastMessage, data: dict) -> bool:
        message_type = data.get("type")
        if message_type == "identity":
            self.loop.call_soon_threadsafe(self.resolve_identity, data)
            return True
        if message_type == "status":
            self.loop.call_soon_threadsafe(self.log_app_error, data)
            return True
        return False

    def resolve_identity(self, data: dict[str, Any]) -> None:
        # An identity nobody asked for, or asked for too late, is not used
        if self.identity_future is None or self.identity_future.done():
            return
        client_id = data.get("clientId")
        pairing_token = data.get("pairingToken")
        if not isinstance(client_id, str) or not client_id or not isinstance(pairing_token, str) or not pairing_token:
            error = ValueError(f"The Cast receiver {self.name} sent an identity without client id or pairing token")
            self.identity_future.set_exception(error)
            return
        self.identity_future.set_result((client_id, pairing_token))

    def log_app_error(self, data: dict[str, Any]) -> None:
        # The app reports its state every second: only an error is logged, once for each message
        if data.get("state") != "error":
            self.last_error_message = None
            return
        message = str(data.get("message"))
        if message == self.last_error_message:
            return
        self.last_error_message = message
        log(LogSeverity.WARNING, f"The Cast receiver {self.name} reports an error: {message}")

    # endregion
