from ov_radio.testing.test_environment import TEMP_DIR

import asyncio
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import patch

from zeroconf.asyncio import AsyncServiceInfo

from ov_radio.database.sessions import session_factory
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.device_service import DeviceService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.radios.device_hub import DeviceState, get_device_hub
from ov_radio.services.radios.radio_player import get_radio_player
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import create_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..cast_finder import CastFinder
from ..finder import Finder, SERVICE_TYPE
from ..song_decoder import SAMPLE_RATE
from ..speaker import Speaker
from .ramp_audio import make_ramp_frames, write_wave_file
from .speaker_player import SpeakerPlayer

MODULE_DIR = Path(__file__).resolve().parents[1]

# The files of the songs, in the local storage of the tests
FILES_KEY = "sendspin"
FILES_DIR = TEMP_DIR / "storage" / FILES_KEY

# Seconds a test waits for something that has to happen, never for the clock to pass
WAIT_SECONDS = 20

# The most the time of a chunk may be off the time of its first frame, and the most a chunk may start off where the
# one before ends, in microseconds
TIME_TOLERANCE_US = 5000
JOIN_TOLERANCE_US = 1000


async def do_nothing(finder: Finder | CastFinder) -> None:
    return None


class SendspinTestCase(ModuleTestCase):
    # The module started, with the browser of the network switched off: the speakers are real players of the client part of
    # the library on 127.0.0.1, which the test hands to the finder as services it made up. Nothing touches the network
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        for finder_class in (Finder, CastFinder):
            for method_name in ("start", "stop"):
                patcher = patch.object(finder_class, method_name, do_nothing)
                patcher.start()
                self.addCleanup(patcher.stop)
        get_radio_player.cache_clear()
        get_device_hub.cache_clear()
        self.addCleanup(get_radio_player.cache_clear)
        self.addCleanup(get_device_hub.cache_clear)
        self.player = get_radio_player()
        self.hub = get_device_hub()
        self.hub.set_state_reader(self.player.find_states, self.player.clock_offset)
        self.addCleanup(self.hub.cancel_sync)
        self.addCleanup(self.player.cancel_timers)
        await super().asyncSetUp()
        self.clock = self.module.clock
        self.module.speakers.RETRY_SECONDS = 0.1
        shutil.rmtree(FILES_DIR, ignore_errors=True)
        FILES_DIR.mkdir(parents=True)
        self.players: list[SpeakerPlayer] = []
        self.song_number = 0
        self.awaited_key = ""
        self.queue = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, self.queue)

        # The speakers the module has told to their radio, as the test hears of it
        self.ready_keys: set[str] = set()
        self.ready_changed = asyncio.Condition()
        self.tell_speaker_changed = self.module.speakers.handle_speaker_changed
        self.module.speakers.handle_speaker_changed = self.note_speaker_changed

        # The volumes the module heard from the speakers, and the ones it told the hub, as the test hears of them
        self.heard_volumes: list[int] = []
        self.hub_volumes: list[tuple[str, int]] = []
        self.volume_event = asyncio.Event()
        self.report_event = asyncio.Event()
        self.handle_volume_report = self.module.speakers.handle_volume_report
        self.module.speakers.handle_volume_report = self.note_volume_report
        self.tell_hub_volume = self.hub.report_volume
        self.hub.report_volume = self.note_hub_volume

        # The changes of state the module told the hub, in order, as the test hears of them
        self.hub_states: list[tuple[str, DeviceState | None]] = []
        self.state_event = asyncio.Event()
        self.tell_hub_state = self.hub.report_device_state
        self.hub.report_device_state = self.note_hub_state
        async with session_factory() as session:
            user = {
                "name": "owner",
                "password": "secret",
                "permissions": [],
            }
            users = await UserService(session).save([user])
        self.owner_id = users[0].id

    async def asyncTearDown(self) -> None:
        # The module first: it holds the connections to the players
        await self.stop_module_and_players()
        await super().asyncTearDown()

    async def note_speaker_changed(self, device_key: str) -> None:
        await self.tell_speaker_changed(device_key)
        async with self.ready_changed:
            if self.module.speakers.find_connected_client(device_key) is None:
                self.ready_keys.discard(device_key)
            else:
                self.ready_keys.add(device_key)
            self.ready_changed.notify_all()

    def note_volume_report(self, speaker: Speaker, volume: int) -> None:
        self.heard_volumes.append(volume)
        self.handle_volume_report(speaker, volume)
        self.volume_event.set()

    async def note_hub_volume(self, module_name: str, device_key: str, volume: int) -> None:
        await self.tell_hub_volume(module_name, device_key, volume)
        self.hub_volumes.append((device_key, volume))
        self.report_event.set()

    async def note_hub_state(self, module_name: str, device_key: str, state: DeviceState | None) -> None:
        # Only a change is kept: the hub drops the same state again
        if self.hub.read_device_state(module_name, device_key) != state:
            self.hub_states.append((device_key, state))
            self.state_event.set()
        await self.tell_hub_state(module_name, device_key, state)

    def list_states(self, player: SpeakerPlayer) -> list[DeviceState | None]:
        # What the hub was told of the speaker, from the start of the test
        states = []
        for device_key, state in self.hub_states:
            if device_key == player.name:
                states.append(state)
        return states

    def read_state(self, player: SpeakerPlayer) -> DeviceState | None:
        return self.hub.read_device_state(self.module.name, player.name)

    async def wait_for_state(self, player: SpeakerPlayer, state: DeviceState | None) -> None:
        # The hub has that state of the speaker now
        while self.read_state(player) != state:
            self.state_event.clear()
            await asyncio.wait_for(self.state_event.wait(), WAIT_SECONDS)

    async def wait_for_heard_volume(self, volume: int) -> None:
        # The module heard a speaker say that volume, which is the answer to an order of it
        while not self.heard_volumes or self.heard_volumes[-1] != volume:
            self.volume_event.clear()
            await asyncio.wait_for(self.volume_event.wait(), WAIT_SECONDS)

    async def wait_for_hub_volume(self, device_key: str, volume: int) -> None:
        while (device_key, volume) not in self.hub_volumes:
            self.report_event.clear()
            await asyncio.wait_for(self.report_event.wait(), WAIT_SECONDS)

    async def wait_for_speaker(self, player: SpeakerPlayer) -> None:
        # The speaker is in the group of its radio, ready to be sent audio
        self.awaited_key = player.name
        async with self.ready_changed:
            await asyncio.wait_for(self.ready_changed.wait_for(self.is_awaited_speaker_ready), WAIT_SECONDS)

    def is_awaited_speaker_ready(self) -> bool:
        return self.awaited_key in self.ready_keys

    async def wait_for_speaker_gone(self, player: SpeakerPlayer) -> None:
        # The speaker is out of the group of its radio, as it cannot take audio
        self.awaited_key = player.name
        async with self.ready_changed:
            await asyncio.wait_for(self.ready_changed.wait_for(self.is_awaited_speaker_gone), WAIT_SECONDS)

    def is_awaited_speaker_gone(self) -> bool:
        return self.awaited_key not in self.ready_keys

    async def wait_for_sync(self) -> None:
        while self.hub.runner_task is not None:
            await asyncio.wait([self.hub.runner_task], timeout=WAIT_SECONDS)

    async def wait_for_playback_message(self) -> None:
        # The next change of what a radio sounds, as the front hears it
        while True:
            message = await asyncio.wait_for(self.queue.get(), WAIT_SECONDS)
            if message["kind"] == "playback":
                return

    async def stop_module_and_players(self) -> None:
        if self.loaded.is_running:
            await self.stop_module()
        for player in self.players:
            await player.stop()
        self.players.clear()

    async def stop_module(self) -> None:
        await get_module_registry().stop_module(self.loaded)

    # region Catalog

    async def create_ramp_song(self, title: str, seconds: float) -> int:
        # A real file whose frames say which one they are, in the order of creation: the first song is the number 0
        song_number = self.song_number
        self.song_number += 1
        name = f"{title}.wav"
        frame_count = round(seconds * SAMPLE_RATE)
        write_wave_file(FILES_DIR / name, make_ramp_frames(song_number, frame_count))
        return await self.save_song_file(title, name, seconds)

    async def save_song_file(self, title: str, name: str, seconds: float) -> int:
        song_id = await create_song(title)
        values = {
            "file": f"local://{FILES_KEY}/{name}",
            "duration": seconds,
            "size": (FILES_DIR / name).stat().st_size,
        }
        await save_song_values(song_id, values)
        return song_id

    async def create_radio(self, name: str, song_ids: list[int]) -> int:
        async with session_factory() as session:
            service = RadioService(session)
            editor = {
                "user_id": self.owner_id,
                "can_edit": True,
            }
            radio = {
                "name": name,
                "users": [editor],
            }
            radios = await service.save([radio])
            await service.add_songs(radios[0].id, song_ids, RadioSongOrigin.HAND)
        return radios[0].id

    async def read_playback(self, radio_id: int) -> dict[str, Any]:
        async with session_factory() as session:
            answers = await self.player.find_states(session, [radio_id])
        return answers[0]

    # endregion

    # region Radios and speakers

    async def make_player(self, name: str, volume: int = 50) -> SpeakerPlayer:
        player = SpeakerPlayer(name, volume)
        await player.start()
        self.players.append(player)
        return player

    def make_service_info(self, player: SpeakerPlayer) -> AsyncServiceInfo:
        properties = {
            "name": player.name,
            "path": "/sendspin",
        }
        return AsyncServiceInfo(
            SERVICE_TYPE,
            f"{player.name}.{SERVICE_TYPE}",
            port=player.port,
            properties=properties,
            parsed_addresses=["127.0.0.1"],
        )

    async def find_player(self, player: SpeakerPlayer) -> None:
        # The finder hears the player: the hub has its device, and the module knows where it listens
        await self.module.finder.report_found_speaker(player.name, self.make_service_info(player))

    async def put_in_radio(self, player: SpeakerPlayer, radio_id: int | None, **values: Any) -> None:
        # In the radio as the settings do it, the old radio woken before the new one; the syncs are waited
        device = await self.save_found_speaker(player.name)
        old_radio_id = device.radio_id
        item = {
            "id": device.id,
            "radio_id": radio_id,
        }
        item.update(values)
        async with session_factory() as session:
            await DeviceService(session).save([item])
        if old_radio_id is not None:
            self.hub.wake_radio(old_radio_id)
        if radio_id is not None:
            self.hub.wake_radio(radio_id)
        await self.wait_for_sync()

    async def save_found_speaker(self, device_key: str) -> Any:
        # The row of a speaker that is found, made when it has none
        device = await self.find_device_row_by_key(device_key)
        if device is not None:
            return device
        item = {
            "module": self.module.name,
            "device_key": device_key,
            "name": self.hub.read_found_name(self.module.name, device_key),
        }
        async with session_factory() as session:
            return (await DeviceService(session).save([item]))[0]

    async def find_device_row(self, player: SpeakerPlayer) -> Any:
        return await self.find_device_row_by_key(player.name)

    async def find_device_row_by_key(self, device_key: str) -> Any:
        async with session_factory() as session:
            return await DeviceService(session).find_device(self.module.name, device_key)

    def build_device(self, player: SpeakerPlayer, volume: int | None = None,
                     output_delay_ms: int | None = None) -> dict[str, Any]:
        return {
            "device_key": player.name,
            "volume": volume,
            "options": {
                "output_delay_ms": output_delay_ms,
            },
        }

    async def sync_radio(self, radio_id: int, devices: list[dict[str, Any]]) -> dict[str, Any]:
        # What the hub does: the state of the radio now, and the module told
        playback = await self.read_playback(radio_id)
        async with session_factory() as session:
            await self.module.sync_radio(radio_id, devices, playback, ModuleContext(session, {}, {}, None))
        return playback

    # endregion

    # region Playing

    async def play_radio(self, radio_id: int, song_id: int | None = None) -> dict[str, Any]:
        async with session_factory() as session:
            playback = await self.player.play_radio(session, radio_id, song_id)
        await self.wait_for_sync()
        return playback

    async def pause_radio(self, radio_id: int) -> dict[str, Any]:
        async with session_factory() as session:
            playback = await self.player.pause_radio(session, radio_id)
        await self.wait_for_sync()
        return playback

    async def seek_radio(self, radio_id: int, position: float) -> dict[str, Any]:
        async with session_factory() as session:
            playback = await self.player.seek_radio(session, radio_id, position)
        await self.wait_for_sync()
        return playback

    async def skip_radio(self, radio_id: int) -> dict[str, Any]:
        async with session_factory() as session:
            playback = await self.player.play_next(session, radio_id)
        await self.wait_for_sync()
        return playback

    async def make_speaker_in_radio(self, name: str, radio_id: int, **values: Any) -> SpeakerPlayer:
        # A speaker found, in the radio and ready for audio, with the radio paused
        speaker = await self.make_player(name)
        await self.find_player(speaker)
        await self.put_in_radio(speaker, radio_id, **values)
        await self.wait_for_speaker(speaker)
        return speaker

    def convert_to_server_us(self, radio_time: float) -> int:
        return self.clock.convert_radio_time_to_server_us(radio_time)

    def check_chunk_times(self, table: list[dict[str, int]], started_at_by_song: dict[int, float]) -> None:
        # The audio of the second p of a song is for the time started_at + p
        for entry in table:
            started_us = self.convert_to_server_us(started_at_by_song[entry["song_number"]])
            expected_us = started_us + round(entry["frame_number"] * 1_000_000 / SAMPLE_RATE)
            self.assertAlmostEqual(entry["server_time_us"], expected_us, delta=TIME_TOLERANCE_US, msg=str(entry))

    def check_no_gap_or_overlap(self, table: list[dict[str, int]]) -> None:
        for previous, following in zip(table, table[1:]):
            previous_end_us = previous["server_time_us"] + round(previous["frame_count"] * 1_000_000 / SAMPLE_RATE)
            message = f"{previous} then {following}"
            self.assertAlmostEqual(following["server_time_us"], previous_end_us, delta=JOIN_TOLERANCE_US, msg=message)

    # endregion
