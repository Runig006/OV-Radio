import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial
from typing import Any

from aiohttp import ClientError
from aiosendspin.noise.keys import Identity
from aiosendspin.noise.trust_store import InMemoryServerPairingStore
from aiosendspin.server import (
    ClientAddedEvent,
    ClientAvailabilityChangedEvent,
    ClientConnectedEvent,
    ClientDisconnectedEvent,
    ClientEvent,
    OutputDelayChangedEvent,
    SendspinClient,
    SendspinEvent,
    SendspinServer,
    VolumeChangedEvent,
)
from aiosendspin.server.roles.player.v1 import PlayerV1Role

from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.services.radios.device_hub import DeviceHub, DeviceState

from .radio_clock import RadioClock
from .speaker import Speaker

SERVER_NAME = "OV-Radio"

# What starts a task of the module: it keeps the task and logs whatever it raises
SpawnTask = Callable[[Coroutine[Any, Any, None]], asyncio.Task]


class Speakers:
    # The connections to the speakers, all of them in ONE SendspinServer, which is never started: it advertises nothing and
    # dials nothing by itself. A speaker is connected only while some radio wants it, and is disconnected when none does.
    # It sends the volume and the output delay the core has, reports the volume the speaker has when the core has none or
    # when somebody turns it on the speaker, and tells the module when a speaker can take audio, or cannot any more, so it
    # joins or leaves what its radio sounds

    # Seconds a dial may take, and seconds before a speaker that did not answer, or said goodbye, is dialed again
    CONNECT_TIMEOUT_SECONDS = 10
    RETRY_SECONDS = 10

    def __init__(self, module_name: str, device_hub: DeviceHub, clock: RadioClock, spawn_task: SpawnTask,
                 handle_speaker_changed: Callable[[str], Awaitable[None]]) -> None:
        self.module_name = module_name
        self.device_hub = device_hub
        self.clock = clock
        self.spawn_task = spawn_task
        self.handle_speaker_changed = handle_speaker_changed
        self.speakers_by_key: dict[str, Speaker] = {}
        self.server: SendspinServer | None = None
        self.remove_server_listener: Callable[[], None] | None = None

    # region Start and stop

    async def start(self) -> None:
        self.server = SendspinServer(
            asyncio.get_running_loop(),
            Identity.generate(),
            SERVER_NAME,
            pairing_store=InMemoryServerPairingStore(),
            allow_unencrypted=True,
            clock=self.clock,
        )
        self.remove_server_listener = self.server.add_event_listener(self.handle_server_event)

    async def close(self) -> None:
        connect_tasks = []
        for speaker in self.speakers_by_key.values():
            if speaker.remove_listener is not None:
                speaker.remove_listener()
            if speaker.connect_task is not None:
                speaker.connect_task.cancel()
                connect_tasks.append(speaker.connect_task)
        await asyncio.gather(*connect_tasks, return_exceptions=True)
        self.speakers_by_key.clear()
        self.remove_server_listener()
        await self.server.close()
        self.server = None

    # endregion

    # region What the module says

    def find_connected_client(self, device_key: str) -> SendspinClient | None:
        # Only one that can take audio: the audio sent before that is lost
        if device_key not in self.speakers_by_key:
            return None
        client = self.speakers_by_key[device_key].client
        if client is None or not self.is_client_ready(client):
            return None
        return client

    def is_client_ready(self, client: SendspinClient) -> bool:
        # Connected and available, with a player role whose state is known: it was not approved before that
        if not client.is_connected or not client.available:
            return False
        if client.awaits_role_state("player"):
            return False
        return bool(client.roles_by_family("player"))

    def set_speaker_url(self, device_key: str, url: str) -> None:
        # The finder found the speaker, or found it somewhere else
        speaker = self.find_or_create_speaker(device_key)
        if speaker.url == url:
            return
        old_url = speaker.url
        speaker.url = url
        if old_url is not None:
            self.drop_connection(speaker, old_url)
        if speaker.is_wanted:
            self.start_connecting(speaker, 0)
        self.spawn_task(self.report_speaker_state(speaker))

    def clear_speaker_url(self, device_key: str) -> None:
        # The finder lost the speaker
        if device_key not in self.speakers_by_key:
            return
        speaker = self.speakers_by_key[device_key]
        old_url = speaker.url
        speaker.url = None
        if old_url is not None:
            self.drop_connection(speaker, old_url)
        self.spawn_task(self.report_speaker_state(speaker))

    def want_speaker(self, device_key: str, volume: int | None, output_delay_ms: int | None) -> None:
        # A radio has the speaker, with what the core wants of it
        speaker = self.find_or_create_speaker(device_key)
        speaker.is_wanted = True
        speaker.volume = volume
        speaker.output_delay_ms = output_delay_ms
        if speaker.client is not None:
            self.spawn_task(self.apply_wanted_settings(speaker))
        elif speaker.url is not None:
            self.start_connecting(speaker, 0)
        self.spawn_task(self.report_speaker_state(speaker))

    async def release_speaker(self, device_key: str) -> None:
        # No radio has the speaker any more
        speaker = self.speakers_by_key[device_key]
        speaker.is_wanted = False
        if speaker.connect_task is not None:
            speaker.connect_task.cancel()
            await asyncio.gather(speaker.connect_task, return_exceptions=True)
        if speaker.url is not None:
            self.drop_connection(speaker, speaker.url)
        await self.report_speaker_state(speaker)

    # endregion

    # region Connection

    def find_or_create_speaker(self, device_key: str) -> Speaker:
        if device_key not in self.speakers_by_key:
            self.speakers_by_key[device_key] = Speaker(device_key)
        return self.speakers_by_key[device_key]

    def start_connecting(self, speaker: Speaker, delay_seconds: float) -> None:
        if speaker.connect_task is not None and not speaker.connect_task.done():
            return
        speaker.connect_task = self.spawn_task(self.connect_speaker(speaker, delay_seconds))

    def drop_connection(self, speaker: Speaker, url: str) -> None:
        # The dial and the session at that url end, and what was ordered is forgotten
        if speaker.connect_task is not None:
            speaker.connect_task.cancel()
            speaker.connect_task = None
        if speaker.remove_listener is not None:
            speaker.remove_listener()
            speaker.remove_listener = None
        self.server.disconnect_from_client(url)
        speaker.client = None
        speaker.is_settled = False
        speaker.ordered_volume = None
        speaker.volume_before_order = None
        speaker.ordered_output_delay_ms = None

    async def connect_speaker(self, speaker: Speaker, delay_seconds: float) -> None:
        # A speaker that does not answer is logged once and dialed again after a pause, while it is wanted. Once it answers
        # the library says so with ClientConnectedEvent, and attach_client takes it from there
        await asyncio.sleep(delay_seconds)
        is_failure_logged = False
        while True:
            try:
                dial = self.server.connect_to_client_and_wait(speaker.url, for_playback=True)
                await asyncio.wait_for(dial, self.CONNECT_TIMEOUT_SECONDS)
                return
            except (ClientError, TimeoutError, OSError) as error:
                if not is_failure_logged:
                    is_failure_logged = True
                    message = f"The speaker {speaker.device_key} at {speaker.url} did not answer: {repr(error)}"
                    log(LogSeverity.WARNING, message)
                await asyncio.sleep(self.RETRY_SECONDS)

    async def attach_client(self, client_id: str) -> None:
        # A client connected: when it is at the url of a speaker it is taken, trusted for playback and told to its radio
        url = self.server.get_client_url(client_id)
        speaker = self.find_speaker_by_url(url)
        if speaker is None:
            return
        await self.server.approve_unpaired(client_id)
        if speaker.remove_listener is not None:
            speaker.remove_listener()
        speaker.client = self.server.get_client(client_id)
        speaker.is_settled = False
        speaker.remove_listener = speaker.client.add_event_listener(partial(self.handle_client_event, speaker))
        await self.report_speaker_state(speaker)
        await self.apply_wanted_settings(speaker)

    # endregion

    # region Events of the library, which come in the thread of the loop

    def handle_server_event(self, server: SendspinServer, event: SendspinEvent) -> None:
        if isinstance(event, ClientConnectedEvent):
            # The url of the client is known after this event, so what needs it goes in a task
            self.spawn_task(self.attach_client(event.client_id))
        elif isinstance(event, ClientAddedEvent):
            speaker = self.find_speaker_by_client_id(event.client_id)
            if speaker is not None:
                self.spawn_task(self.apply_wanted_settings(speaker))
                self.spawn_task(self.report_speaker_state(speaker))
        elif isinstance(event, ClientDisconnectedEvent):
            # The library redials by itself a connection that dropped; one that ended with a goodbye is dialed again here
            speaker = self.find_speaker_by_client_id(event.client_id)
            if speaker is None:
                return
            self.spawn_task(self.handle_speaker_changed(speaker.device_key))
            self.spawn_task(self.report_speaker_state(speaker))
            if speaker.is_wanted and event.goodbye_reason is not None:
                self.start_connecting(speaker, self.RETRY_SECONDS)

    def find_speaker_by_url(self, url: str | None) -> Speaker | None:
        for speaker in self.speakers_by_key.values():
            if speaker.url == url:
                return speaker
        return None

    def find_speaker_by_client_id(self, client_id: str) -> Speaker | None:
        for speaker in self.speakers_by_key.values():
            if speaker.client is not None and speaker.client.client_id == client_id:
                return speaker
        return None

    def handle_client_event(self, speaker: Speaker, client: SendspinClient, event: ClientEvent) -> None:
        if isinstance(event, VolumeChangedEvent):
            self.handle_volume_report(speaker, event.volume)
            self.spawn_task(self.apply_wanted_settings(speaker))
        elif isinstance(event, ClientAvailabilityChangedEvent) and not event.available:
            self.spawn_task(self.handle_speaker_changed(speaker.device_key))
        elif isinstance(event, OutputDelayChangedEvent | ClientAvailabilityChangedEvent):
            self.spawn_task(self.apply_wanted_settings(speaker))
        if isinstance(event, VolumeChangedEvent | ClientAvailabilityChangedEvent):
            # In a task, so it is worked out when the library is done with the state that came: the hold of the role is
            # released after the events of the availability, and the mute can come with a volume that is the same
            self.spawn_task(self.report_speaker_state(speaker))

    def handle_volume_report(self, speaker: Speaker, volume: int) -> None:
        # The state a connection opens with is not a change: it is compared with what the core wants
        if not speaker.is_settled:
            return
        if speaker.ordered_volume is not None:
            # The echo of our order is no change, and neither is the old volume still reported before the order is done
            if volume == speaker.ordered_volume:
                speaker.ordered_volume = None
                return
            if volume == speaker.volume_before_order:
                return
            speaker.ordered_volume = None
        if volume == speaker.volume:
            return
        speaker.volume = volume
        self.spawn_task(self.device_hub.report_volume(self.module_name, speaker.device_key, volume))

    # endregion

    # region The state of a speaker

    def find_speaker_state(self, speaker: Speaker) -> DeviceState | None:
        # The one place that works it out; report_speaker_state is called wherever something it reads can change
        if not speaker.is_wanted or speaker.url is None:
            return None
        client = speaker.client
        if client is None or not client.is_connected or client.awaits_role_state("player"):
            # The library keeps the availability and the mute of the last connection, which say nothing about this one
            # until its state arrives and releases the hold of the role
            return DeviceState.CONNECTING
        role = self.find_player_role(client)
        if role is None:
            return DeviceState.CONNECTING
        if not client.available:
            return DeviceState.BUSY
        if role.muted:
            return DeviceState.MUTED
        if speaker.is_fed:
            return DeviceState.PLAYING
        return DeviceState.READY

    async def report_speaker_state(self, speaker: Speaker) -> None:
        state = self.find_speaker_state(speaker)
        await self.device_hub.report_device_state(self.module_name, speaker.device_key, state)

    def update_speaker_feeding(self, device_key: str, is_fed: bool) -> None:
        # RadioOutput says whether it is sending audio to the speaker
        speaker = self.speakers_by_key[device_key]
        if speaker.is_fed == is_fed:
            return
        speaker.is_fed = is_fed
        self.spawn_task(self.report_speaker_state(speaker))

    # endregion

    # region What the core wants

    def find_player_role(self, client: SendspinClient) -> PlayerV1Role | None:
        roles = client.roles_by_family("player")
        if not roles:
            return None
        return roles[0]

    async def apply_wanted_settings(self, speaker: Speaker) -> None:
        # A speaker that can take audio is told to its radio. What it takes is in its state, and until it is known there is
        # nothing to compare
        if speaker.client is None or not self.is_client_ready(speaker.client):
            return
        await self.handle_speaker_changed(speaker.device_key)
        role = self.find_player_role(speaker.client)
        if role is None or not role.state_supported_commands:
            return
        speaker.is_settled = True
        await self.apply_wanted_volume(speaker, role)
        self.apply_wanted_output_delay(speaker, role)

    async def apply_wanted_volume(self, speaker: Speaker, role: PlayerV1Role) -> None:
        if speaker.volume is None:
            await self.device_hub.report_volume(self.module_name, speaker.device_key, role.volume)
            return
        if role.volume == speaker.volume:
            speaker.ordered_volume = None
            return
        if speaker.ordered_volume == speaker.volume:
            return
        speaker.volume_before_order = role.volume
        speaker.ordered_volume = speaker.volume
        role.set_player_volume(speaker.volume)

    def apply_wanted_output_delay(self, speaker: Speaker, role: PlayerV1Role) -> None:
        if speaker.output_delay_ms is None:
            return
        if role.output_delay_ms == speaker.output_delay_ms:
            speaker.ordered_output_delay_ms = None
            return
        if speaker.ordered_output_delay_ms == speaker.output_delay_ms:
            return
        speaker.ordered_output_delay_ms = speaker.output_delay_ms
        role.set_output_delay(speaker.output_delay_ms)

    # endregion
