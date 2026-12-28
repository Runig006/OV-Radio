import asyncio
from collections.abc import Callable
from typing import Any

from aiohttp import web
from aiosendspin.client import SendspinClient
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, PlayerCommand, Roles
from aiosendspin.noise.keys import Identity
from aiosendspin.noise.trust_store import InMemoryClientPairingStore

from ..song_decoder import BYTES_PER_FRAME, CHANNELS, SAMPLE_RATE

# Bytes of audio the player says it can hold: more than the module sends ahead
BUFFER_CAPACITY_BYTES = 4_000_000


class SpeakerPlayer:
    # A real Sendspin player from the client part of the library, listening on 127.0.0.1 with unpaired access, that makes
    # no sound: it keeps every audio chunk with the time of the server it was sent for

    def __init__(self, name: str, volume: int = 50) -> None:
        self.name = name
        self.volume = volume
        self.client: SendspinClient | None = None
        self.runner: web.AppRunner | None = None
        self.port = 0
        self.transport: asyncio.Transport | None = None

        # While true the player answers 503 to whoever dials it, and while true it takes a volume order and does not say so
        self.is_refusing = False
        self.is_holding_orders = False

        # What it got: the audio as (server time in microseconds, PCM), and how many times each thing came
        self.chunks: list[tuple[int, bytes]] = []
        self.stream_start_count = 0
        self.stream_clear_count = 0
        self.stream_end_count = 0
        self.dial_count = 0
        self.awaited_dials = 0
        self.restart_indexes: list[int] = []
        self.volume_commands: list[int] = []
        self.output_delay_commands: list[int] = []
        self.tasks: set[asyncio.Task] = set()
        self.changed = asyncio.Condition()

    # region Start and stop

    async def start(self) -> None:
        support = ClientHelloPlayerSupport(
            supported_formats=[SupportedAudioFormat(AudioCodec.PCM, CHANNELS, SAMPLE_RATE, 16)],
            buffer_capacity=BUFFER_CAPACITY_BYTES,
        )
        self.client = SendspinClient(
            Identity.generate(),
            self.name,
            [Roles.PLAYER],
            pairing_store=InMemoryClientPairingStore(),
            player_support=support,
            initial_volume=self.volume,
            state_supported_commands=[PlayerCommand.VOLUME, PlayerCommand.SET_OUTPUT_DELAY],
        )
        await self.client.set_unpaired_access(enabled=True)
        self.client.add_audio_chunk_listener(self.handle_audio_chunk)
        self.client.add_stream_start_listener(self.handle_stream_start)
        self.client.add_stream_clear_listener(self.handle_stream_clear)
        self.client.add_stream_end_listener(self.handle_stream_end)
        self.client.add_server_command_listener(self.handle_server_command)
        self.client.add_disconnect_listener(self.handle_disconnect)
        await self.start_listening()
        self.port = self.runner.addresses[0][1]

    async def start_listening(self) -> None:
        app = web.Application()
        app.router.add_get("/sendspin", self.handle_dial)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port)
        await site.start()

    async def stop_listening(self) -> None:
        await self.runner.cleanup()
        self.runner = None

    async def stop(self) -> None:
        await self.client.disconnect()
        if self.runner is not None:
            await self.stop_listening()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def read_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/sendspin"

    # endregion

    # region What the server does to it

    async def handle_dial(self, request: web.Request) -> web.WebSocketResponse:
        self.dial_count += 1
        self.spawn_task(self.announce_change())
        if self.is_refusing:
            raise web.HTTPServiceUnavailable()
        websocket = web.WebSocketResponse()
        await websocket.prepare(request)
        self.transport = request.transport
        await self.client.attach_websocket(websocket)
        return websocket

    def handle_audio_chunk(self, server_time_us: int, data: bytes, audio_format: Any, send_ahead_us: int) -> None:
        self.chunks.append((server_time_us, data))
        self.spawn_task(self.announce_change())

    def handle_stream_start(self, message: Any) -> None:
        self.stream_start_count += 1
        self.spawn_task(self.announce_change())

    def handle_stream_clear(self, message: Any) -> None:
        self.stream_clear_count += 1
        self.restart_indexes.append(len(self.chunks))
        self.spawn_task(self.announce_change())

    def handle_stream_end(self, roles: list[str] | None) -> None:
        self.stream_end_count += 1
        self.restart_indexes.append(len(self.chunks))
        self.spawn_task(self.announce_change())

    def handle_disconnect(self) -> None:
        self.spawn_task(self.announce_change())

    def handle_server_command(self, payload: Any) -> None:
        command = payload.player
        if command.command == PlayerCommand.VOLUME:
            self.volume_commands.append(command.volume)
            if not self.is_holding_orders:
                self.spawn_task(self.say_volume(command.volume))
        elif command.command == PlayerCommand.SET_OUTPUT_DELAY:
            self.output_delay_commands.append(command.output_delay_ms)
        self.spawn_task(self.announce_change())

    # endregion

    # region What the test does to it

    def spawn_task(self, coroutine: Any) -> None:
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def announce_change(self) -> None:
        async with self.changed:
            self.changed.notify_all()

    async def say_volume(self, volume: int) -> None:
        # What a speaker does with a volume it is ordered: it takes it and says so
        self.volume = volume
        await self.client.send_player_state(available=True, volume=volume, muted=False)

    async def turn_volume(self, volume: int) -> None:
        # Somebody turns the knob of the speaker
        self.volume = volume
        await self.client.send_player_state(available=True, volume=volume, muted=False)

    async def say_available(self, is_available: bool) -> None:
        # Something else uses the speaker, or it is free again
        await self.client.send_player_state(available=is_available, volume=self.volume, muted=False)

    async def say_muted(self, is_muted: bool) -> None:
        # Somebody mutes the speaker, or gives it its sound back
        await self.client.send_player_state(available=True, volume=self.volume, muted=is_muted)

    async def say_goodbye(self) -> None:
        # The speaker restarts: it says goodbye, and answers the next dial
        await self.client.disconnect()

    def cut_connection(self) -> None:
        # The network drops: nobody says goodbye
        self.transport.abort()

    async def wait_until(self, is_ready: Callable[[], bool], seconds: float) -> None:
        # Waits for the player to hear something, not for the clock
        async with self.changed:
            await asyncio.wait_for(self.changed.wait_for(is_ready), seconds)

    def has_dialed(self) -> bool:
        return self.dial_count >= self.awaited_dials

    async def wait_for_dials(self, dial_count: int) -> None:
        self.awaited_dials = dial_count
        await self.wait_until(self.has_dialed, 20)

    def is_disconnected(self) -> bool:
        return not self.client.connected

    def count_frames(self) -> int:
        frames = 0
        for _, data in self.chunks:
            frames += len(data) // BYTES_PER_FRAME
        return frames

    # endregion

