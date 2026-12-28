import asyncio
import math
from typing import Any

from aiosendspin.server import AudioFormat, SendspinClient, SendspinGroup
from aiosendspin.server.push_stream import PushStream

from ov_radio.modules.module_log import log_exception
from ov_radio.services.radios.device_hub import DeviceHub

from .radio_clock import RadioClock
from .song_decoder import BYTES_PER_FRAME, CHANNELS, SAMPLE_RATE, SongDecoder
from .speakers import SpawnTask, Speakers

AUDIO_FORMAT = AudioFormat(sample_rate=SAMPLE_RATE, bit_depth=16, channels=CHANNELS)

# Microseconds of audio that go ahead of the time, no more, so a skip is quick
BUFFER_US = 5_000_000

# What a commit may be off from the time wanted before it counts as late, and the most two starts of one song may differ
# to be the same start, in microseconds
TOLERANCE_US = 20_000

# Added to the first moment the speakers can, so the first block does not get there late
START_MARGIN_US = 100_000


class RadioOutput:
    # What sounds on the speakers of one radio, which are ONE group so they sound together. The radio is the clock: the
    # audio of the second p of a song is sent to sound at started_at + p. One task decodes and pushes, and it goes on
    # with the next song in the same stream so nothing is heard between them. A new state that is not what is being sent
    # starts the task again from where the radio is

    def __init__(self, radio_id: int, device_hub: DeviceHub, speakers: Speakers, clock: RadioClock,
                 spawn_task: SpawnTask) -> None:
        self.radio_id = radio_id
        self.device_hub = device_hub
        self.speakers = speakers
        self.clock = clock
        self.spawn_task = spawn_task

        # One change at a time: the call of the radio and the speakers that connect later; and what wakes the task that waits
        # for the radio to reach a song it has sent
        self.lock = asyncio.Lock()
        self.playback_changed = asyncio.Event()

        # What is wanted: the speakers of the radio and what it sounds
        self.device_keys: list[str] = []
        self.playback: dict[str, Any] | None = None

        # The group of the speakers that joined, and what is being sent: the task and the songs it has put in the stream
        self.group: SendspinGroup | None = None
        self.clients_by_key: dict[str, SendspinClient] = {}
        self.feed_task: asyncio.Task | None = None
        self.sounding_songs: list[dict[str, Any]] = []

        # The speakers Speakers was last told that this output sends audio to
        self.fed_keys: list[str] = []

    # region What the module says

    def has_speaker(self, device_key: str) -> bool:
        return device_key in self.device_keys

    def list_speaker_keys(self) -> list[str]:
        return list(self.device_keys)

    async def apply_state(self, device_keys: list[str], playback: dict[str, Any] | None) -> None:
        async with self.lock:
            self.device_keys = list(device_keys)
            self.playback = playback
            self.playback_changed.set()
            await self.update_members()
            await self.update_feeding()
            self.update_fed_speakers()

    async def remove_speaker(self, device_key: str) -> None:
        # The speaker goes to another radio
        async with self.lock:
            self.device_keys.remove(device_key)
            await self.update_members()
            await self.update_feeding()
            self.update_fed_speakers()

    async def update_speaker(self, device_key: str) -> None:
        # A speaker of the radio can take audio now, or cannot any more
        async with self.lock:
            if device_key not in self.device_keys:
                return
            await self.update_members()
            await self.update_feeding()
            self.update_fed_speakers()

    # endregion

    # region Group

    async def update_members(self) -> None:
        # One that said goodbye or is not available leaves too, and the library may have moved it to a group of its own: it
        # joins again when it is back
        for device_key, client in list(self.clients_by_key.items()):
            is_ready = self.speakers.find_connected_client(device_key) is client
            if device_key not in self.device_keys or not is_ready or client.group is not self.group:
                await self.leave_group(device_key)
        for device_key in self.device_keys:
            if device_key in self.clients_by_key:
                continue
            client = self.speakers.find_connected_client(device_key)
            if client is not None:
                await self.join_group(device_key, client)

    async def leave_group(self, device_key: str) -> None:
        client = self.clients_by_key.pop(device_key)
        await self.group.remove_client(client)
        if not self.clients_by_key:
            self.group = None

    async def join_group(self, device_key: str, client: SendspinClient) -> None:
        # A speaker that joins a group that is sounding comes in at the point the radio is
        if self.group is None:
            self.group = client.group
        else:
            await self.group.add_client(client)
        self.clients_by_key[device_key] = client

    # endregion

    # region Feeding

    def update_fed_speakers(self) -> None:
        # Once at the end of a change, so a task that is replaced does not turn the speakers off and on in the middle of it
        fed_keys = []
        if self.feed_task is not None and not self.feed_task.done():
            fed_keys = list(self.clients_by_key.keys())
        self.tell_fed_speakers(fed_keys)

    def tell_fed_speakers(self, fed_keys: list[str]) -> None:
        for device_key in self.fed_keys:
            if device_key not in fed_keys:
                self.speakers.update_speaker_feeding(device_key, False)
        for device_key in fed_keys:
            if device_key not in self.fed_keys:
                self.speakers.update_speaker_feeding(device_key, True)
        self.fed_keys = list(fed_keys)

    def is_sounding_playback(self, playback: dict[str, Any] | None) -> bool:
        if playback is None:
            return False
        if playback["song_id"] is None or playback["is_paused"]:
            return False
        return playback["started_at"] is not None and playback["duration"] is not None

    async def update_feeding(self) -> None:
        if not self.clients_by_key or not self.is_sounding_playback(self.playback):
            await self.stop_feeding()
            return
        if self.is_already_sounding(self.playback):
            return
        await self.stop_feeding()
        self.feed_task = self.spawn_task(self.keep_feeding(self.playback))

    async def stop_feeding(self) -> None:
        # Silence at once, the speakers stay connected
        if self.feed_task is not None:
            self.feed_task.cancel()
            await asyncio.gather(self.feed_task, return_exceptions=True)
            self.feed_task = None
        self.sounding_songs = []
        if self.group is not None:
            await self.group.stop()

    def is_already_sounding(self, playback: dict[str, Any]) -> bool:
        # The state is a song the stream has already, with the same start: there is nothing to touch
        now = self.clock.convert_server_us_to_radio_time(self.clock.now_us())
        remaining_songs = []
        for song in self.sounding_songs:
            if song["started_at"] + song["duration"] > now:
                remaining_songs.append(song)
        self.sounding_songs = remaining_songs
        for song in remaining_songs:
            if self.is_same_song(song, playback):
                return True
        return False

    def is_same_song(self, first: dict[str, Any], second: dict[str, Any]) -> bool:
        if first["song_id"] != second["song_id"]:
            return False
        return abs(first["started_at"] - second["started_at"]) * 1_000_000 <= TOLERANCE_US

    async def keep_feeding(self, state: dict[str, Any]) -> None:
        # A song that cannot be read or decoded leaves the output waiting for the next state
        try:
            while state is not None:
                state = await self.run_stream(state)
        except Exception:
            self.sounding_songs = []
            log_exception(f"The radio {self.radio_id} could not be played on its speakers")
        # A task that was replaced is cancelled and never gets here, so it cannot turn off the speakers of the new one
        if self.feed_task is asyncio.current_task():
            self.tell_fed_speakers([])

    async def run_stream(self, state: dict[str, Any]) -> dict[str, Any] | None:
        # One stream, started where the radio is and going on with the songs that follow. It answers the state to start
        # again from when something is late or the radio sounds what was not sent, None when there is nothing to send
        stream = self.group.start_stream()
        first_moment_us = await stream.commit_audio()
        song = self.read_song(state)
        started_us = self.clock.convert_radio_time_to_server_us(song["started_at"])
        wanted_us = max(first_moment_us + START_MARGIN_US, started_us)
        start_frame = math.ceil((wanted_us - started_us) * SAMPLE_RATE / 1_000_000)
        is_start = True
        while True:
            total_frames = round(song["duration"] * SAMPLE_RATE)
            if start_frame >= total_frames:
                return await self.read_sounding_state()
            self.sounding_songs.append(song)
            if not await self.feed_song(stream, song, start_frame, is_start):
                return await self.read_sounding_state()
            started_us = self.clock.convert_radio_time_to_server_us(song["started_at"])
            end_us = self.find_frame_us(started_us, total_frames)
            following, restart_state = await self.find_song_after(stream, song, end_us)
            if following is None:
                return restart_state
            song = following
            start_frame = 0
            is_start = False

    async def find_song_after(self, stream: PushStream, song: dict[str, Any],
                              end_us: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        # What the radio says now decides: the song that follows what was sent, or the state to start again from when the
        # radio sounds something else; both None when there is nothing more to send, and then the end of the audio is
        # flushed. A radio that has not reached the last song sent says nothing about what follows it, so it is waited for
        while True:
            self.playback_changed.clear()
            fresh = await self.read_state()
            if not self.is_sounding_playback(fresh):
                await stream.flush_audio()
                return None, None
            following = self.find_following_song(fresh, song, end_us)
            if following is not None:
                return following, None
            if self.is_same_song(fresh, song):
                await stream.flush_audio()
                return None, None
            if not self.is_sent_song(fresh):
                return None, fresh
            await self.playback_changed.wait()

    def is_sent_song(self, state: dict[str, Any]) -> bool:
        for song in self.sounding_songs:
            if self.is_same_song(song, state):
                return True
        return False

    async def feed_song(self, stream: PushStream, song: dict[str, Any], start_frame: int, is_start: bool) -> bool:
        # False when a block came out late: the machine was slow and the radio is somewhere else
        started_us = self.clock.convert_radio_time_to_server_us(song["started_at"])
        frame_index = start_frame
        is_first_block = True
        async with SongDecoder(song["song_id"], song["duration"]) as decoder:
            await decoder.open_song(start_frame)
            while True:
                block = await decoder.read_block()
                if not block:
                    return True
                wanted_us = self.find_frame_us(started_us, frame_index)
                stream.prepare_audio(block, AUDIO_FORMAT)
                if is_start and is_first_block:
                    committed_us = await stream.commit_audio(play_start_us=wanted_us)
                else:
                    committed_us = await stream.commit_audio()
                is_first_block = False
                if abs(committed_us - wanted_us) > TOLERANCE_US:
                    return False
                frame_index += len(block) // BYTES_PER_FRAME
                await stream.sleep_to_limit_buffer(BUFFER_US)

    def find_frame_us(self, started_us: int, frame_index: int) -> int:
        return started_us + round(frame_index * 1_000_000 / SAMPLE_RATE)

    def read_song(self, state: dict[str, Any]) -> dict[str, Any]:
        return {
            "song_id": state["song_id"],
            "started_at": state["started_at"],
            "duration": state["duration"],
        }

    def find_following_song(self, fresh: dict[str, Any], song: dict[str, Any], end_us: int) -> dict[str, Any] | None:
        # What the radio sounds next, when it starts where the song sent ends: nothing is heard between them. What follows
        # is what the player says now, not what it said when the speakers were last told, as the queue may have changed
        following = None
        if self.is_same_song(fresh, song):
            next_song = fresh["next"]
            if next_song is not None and next_song["starts_at"] is not None:
                following = {
                    "song_id": next_song["song_id"],
                    "started_at": next_song["starts_at"],
                    "duration": next_song["duration"],
                }
        else:
            following = self.read_song(fresh)
        if following is None:
            return None
        following_us = self.clock.convert_radio_time_to_server_us(following["started_at"])
        if abs(following_us - end_us) > TOLERANCE_US:
            return None
        return following

    async def read_state(self) -> dict[str, Any]:
        return await self.device_hub.read_radio_state(self.radio_id)

    async def read_sounding_state(self) -> dict[str, Any] | None:
        state = await self.read_state()
        if self.is_sounding_playback(state):
            return state
        return None

    # endregion
