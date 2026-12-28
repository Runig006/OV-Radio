import asyncio
import logging
import time
from functools import lru_cache
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.radios.device_hub import get_device_hub
from ov_radio.services.radios.playback_type import PlaybackType
from ov_radio.services.radios.radio_auto_discover import get_radio_auto_discover
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# Seconds between an order and the moment its song sounds: every follower has the order before its time, and all of them
# change at once
START_LEAD_SECONDS = 0.3

# Seconds after the end of a song that the next one still starts at that exact moment; later (the machine slept) it starts
# now, so the radio does not run through its queue
MAX_LATE_SECONDS = 5


class RadioPlayer:
    # What sounds in each radio, the same for everybody who has it open: the server decides, the browsers follow. A radio
    # plays on with nobody listening, until an editor pauses it or its queue ends, so the browsers never tell the server who
    # is there. It lives in the memory of the process, and OV-Radio runs one uvicorn process. Everything runs in the thread
    # of the loop.
    #
    # The time is real time, epoch seconds that never jump when the system clock is corrected. The state of a radio: song_id
    # and duration in seconds (None with an empty queue, and None for what has no end), is_paused, position (where it was
    # paused, or where it started from when it sounds) and started_at (the epoch time at which second 0 of the song sounds,
    # if it sounds). The second it is at is never stored: it is worked out from the start time. An order puts started_at
    # START_LEAD_SECONDS ahead, and pausing is immediate. At the natural end of a song the next one starts at the exact
    # moment the first one ended. The next entry that can sound is worked out when the state is read, never stored. Only the
    # marker of the song is written to SQL

    def __init__(self) -> None:
        self.states: dict[int, dict[str, Any]] = {}
        self.timers: dict[int, asyncio.TimerHandle] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.tasks: set[asyncio.Task] = set()

        # What turns the monotonic clock into epoch time, taken once: a correction of the system clock moves no song
        self.clock_offset = time.time() - time.monotonic()

    # region Clock and timers

    def read_clock(self) -> float:
        return time.monotonic() + self.clock_offset

    def read_lead_moment(self) -> float:
        # The epoch time at which what an order starts now sounds
        return self.read_clock() + START_LEAD_SECONDS

    def choose_start_after_end(self, ended_at: float) -> float:
        # The next song starts where the one before ended, so the radio never drifts; if that was long ago it starts now
        if self.read_clock() - ended_at > MAX_LATE_SECONDS:
            return self.read_lead_moment()
        return ended_at

    def schedule_song_end(self, radio_id: int, song_id: int, delay: float) -> None:
        self.cancel_timer(radio_id)
        self.timers[radio_id] = asyncio.get_running_loop().call_later(delay, self.launch_song_end, radio_id, song_id)

    def schedule_state_end(self, radio_id: int) -> None:
        # The song ends its duration after started_at; what has no duration has no end, so it has no timer
        state = self.states[radio_id]
        self.cancel_timer(radio_id)
        if state["duration"] is None:
            return
        delay = state["started_at"] + state["duration"] - self.read_clock()
        self.schedule_song_end(radio_id, state["song_id"], delay)

    def cancel_timer(self, radio_id: int) -> None:
        if radio_id in self.timers:
            self.timers.pop(radio_id).cancel()

    def launch_song_end(self, radio_id: int, song_id: int) -> None:
        # The timer fired: its work is a task of its own, and the timer is spent
        del self.timers[radio_id]
        task = asyncio.create_task(self.end_song(radio_id, song_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def cancel_timers(self) -> None:
        # The shutdown of the app
        for radio_id in list(self.timers.keys()):
            self.cancel_timer(radio_id)
        for task in list(self.tasks):
            task.cancel()

    # endregion

    # region State

    def find_lock(self, radio_id: int) -> asyncio.Lock:
        if radio_id not in self.locks:
            self.locks[radio_id] = asyncio.Lock()
        return self.locks[radio_id]

    def build_idle_state(self, song_id: int | None, duration: float | None) -> dict[str, Any]:
        return {
            "song_id": song_id,
            "duration": duration,
            "is_paused": True,
            "position": 0,
            "started_at": 0.0,
        }

    def read_position(self, state: dict[str, Any]) -> float:
        # Before the start of its sound (the lead of an order) it is where it starts from; what has no end has no top
        if state["is_paused"]:
            return state["position"]
        position = max(self.read_clock() - state["started_at"], state["position"])
        if state["duration"] is None:
            return position
        return min(position, state["duration"])

    def build_next(self, state: dict[str, Any], following: tuple[int, float] | None) -> dict[str, Any] | None:
        # The next entry that can sound, and when it starts if the song sounds
        if following is None:
            return None
        starts_at = None
        if not state["is_paused"]:
            starts_at = state["started_at"] + state["duration"]
        return {
            "type": PlaybackType.SONG,
            "song_id": following[0],
            "duration": following[1],
            "starts_at": starts_at,
        }

    def build_answer(self, radio_id: int, following: tuple[int, float] | None) -> dict[str, Any]:
        state = self.states[radio_id]
        playback_type = None
        if state["song_id"] is not None:
            playback_type = PlaybackType.SONG
        started_at = None
        if not state["is_paused"]:
            started_at = state["started_at"]
        return {
            "radio_id": radio_id,
            "type": playback_type,
            "song_id": state["song_id"],
            "position": self.read_position(state),
            "is_paused": state["is_paused"],
            "duration": state["duration"],
            "started_at": started_at,
            "server_time": self.read_clock(),
            "next": self.build_next(state, following),
        }

    async def build_answers(self, session: AsyncSession, radio_ids: list[int]) -> list[dict[str, Any]]:
        # What follows the song of each radio is read in one query for all of them; a radio with no song, or with one that
        # has no end, has no next
        current_song_ids = {}
        for radio_id in radio_ids:
            state = self.states[radio_id]
            if state["song_id"] is not None and state["duration"] is not None:
                current_song_ids[radio_id] = state["song_id"]
        following = {}
        if current_song_ids:
            following = await RadioService(session).find_next_playable_songs(current_song_ids)
        answers = []
        for radio_id in radio_ids:
            answers.append(self.build_answer(radio_id, following.get(radio_id)))
        return answers

    async def build_single_answer(self, session: AsyncSession, radio_id: int) -> dict[str, Any]:
        answers = await self.build_answers(session, [radio_id])
        return answers[0]

    def publish_playback(self, radio_id: int) -> None:
        # Only the id: the front reads the state again through a route that checks who may see it. The speakers of the radio
        # are woken too, to sound what it sounds now
        get_ws_hub().publish_change("playback", [radio_id], [])
        get_device_hub().wake_radio(radio_id)

    async def load_radios(self, session: AsyncSession, radio_ids: list[int]) -> None:
        # A radio is loaded on first use from its marker, or its first entry, paused at the start. One on an empty queue
        # looks again: songs may have come in
        wanted_ids = []
        for radio_id in radio_ids:
            if radio_id not in self.states or self.states[radio_id]["song_id"] is None:
                wanted_ids.append(radio_id)
        if not wanted_ids:
            return
        current = await RadioService(session).find_current_entries(wanted_ids)
        for radio_id in wanted_ids:
            # Another operation may have loaded it while the query ran
            if radio_id in self.states and self.states[radio_id]["song_id"] is not None:
                continue
            if radio_id in current:
                self.states[radio_id] = self.build_idle_state(current[radio_id][0], current[radio_id][1])
            else:
                self.states[radio_id] = self.build_idle_state(None, None)

    async def find_states(self, session: AsyncSession, radio_ids: list[int]) -> list[dict[str, Any]]:
        await self.load_radios(session, radio_ids)
        return await self.build_answers(session, radio_ids)

    # endregion

    # region Changes of the playback; the lock of the radio is held by the caller

    async def start_song(self, service: RadioService, radio_id: int, song_id: int, duration: float | None,
                         ended_at: float | None) -> None:
        # The marker is written only when the song changes, before the memory: a failure leaves the radio as it was. The
        # song follows another that ended at ended_at, or an order starts it (ended_at None)
        state = self.states[radio_id]
        has_changed = state["song_id"] != song_id
        if has_changed:
            await service.move_marker(radio_id, song_id)
        state["song_id"] = song_id
        state["duration"] = duration
        state["is_paused"] = False
        state["position"] = 0
        if ended_at is None:
            state["started_at"] = self.read_lead_moment()
        else:
            state["started_at"] = self.choose_start_after_end(ended_at)
        self.schedule_state_end(radio_id)
        self.publish_playback(radio_id)

        # The song the radio is on changed: the automatic discover looks whether the queue ahead of it is short. It never
        # raises, so the playback stays as it is whatever happens there
        if has_changed:
            await get_radio_auto_discover().check_radio(service.session, radio_id)

    def resume_song(self, radio_id: int) -> None:
        state = self.states[radio_id]
        state["is_paused"] = False
        state["started_at"] = self.read_lead_moment() - state["position"]
        self.schedule_state_end(radio_id)
        self.publish_playback(radio_id)

    def pause_song(self, radio_id: int) -> None:
        state = self.states[radio_id]
        if state["is_paused"]:
            return
        state["position"] = self.read_position(state)
        state["is_paused"] = True
        self.cancel_timer(radio_id)
        self.publish_playback(radio_id)

    def pause_at_start(self, radio_id: int) -> None:
        state = self.states[radio_id]
        state["position"] = 0
        state["is_paused"] = True
        self.cancel_timer(radio_id)
        self.publish_playback(radio_id)

    # endregion

    # region Operations of the routes

    async def play_radio(self, session: AsyncSession, radio_id: int, song_id: int | None) -> dict[str, Any]:
        # Without a song it goes on from where it is; with one, that entry of the queue from the start
        async with self.find_lock(radio_id):
            await self.load_radios(session, [radio_id])
            service = RadioService(session)
            if song_id is not None:
                duration = await service.read_playable_duration(radio_id, song_id)
                await self.start_song(service, radio_id, song_id, duration, None)
            else:
                await self.resume_current_song(service, radio_id)
            return await self.build_single_answer(session, radio_id)

    async def resume_current_song(self, service: RadioService, radio_id: int) -> None:
        state = self.states[radio_id]
        if state["song_id"] is None:
            raise InvalidInputError(f"The radio {radio_id} has no songs to play")
        await service.read_playable_duration(radio_id, state["song_id"])
        if state["is_paused"]:
            self.resume_song(radio_id)

    async def pause_radio(self, session: AsyncSession, radio_id: int) -> dict[str, Any]:
        async with self.find_lock(radio_id):
            await self.load_radios(session, [radio_id])
            self.pause_song(radio_id)
            return await self.build_single_answer(session, radio_id)

    async def seek_radio(self, session: AsyncSession, radio_id: int, position: float) -> dict[str, Any]:
        async with self.find_lock(radio_id):
            await self.load_radios(session, [radio_id])
            state = self.states[radio_id]
            if state["song_id"] is None:
                raise InvalidInputError(f"The radio {radio_id} has no song to seek in")
            if state["duration"] is None:
                raise InvalidInputError(f"Song {state['song_id']} cannot be played yet")
            # Written as what is allowed: a NaN is neither below 0 nor past the end, and it is refused too
            if not 0 <= position < state["duration"]:
                raise InvalidInputError(f"The position has to be from 0 up to the {state['duration']} seconds of the song")
            state["position"] = position
            if not state["is_paused"]:
                state["started_at"] = self.read_lead_moment() - position
                self.schedule_state_end(radio_id)
            self.publish_playback(radio_id)
            return await self.build_single_answer(session, radio_id)

    async def play_next(self, session: AsyncSession, radio_id: int) -> dict[str, Any]:
        return await self.play_adjacent(session, radio_id, True)

    async def play_previous(self, session: AsyncSession, radio_id: int) -> dict[str, Any]:
        return await self.play_adjacent(session, radio_id, False)

    async def play_adjacent(self, session: AsyncSession, radio_id: int, is_next: bool) -> dict[str, Any]:
        # The next or previous playable entry, from the start
        async with self.find_lock(radio_id):
            await self.load_radios(session, [radio_id])
            service = RadioService(session)
            state = self.states[radio_id]
            if state["song_id"] is None:
                raise InvalidInputError(f"The radio {radio_id} has no songs to play")
            adjacent = await service.find_adjacent_playable_song(radio_id, state["song_id"], is_next)
            if adjacent is None:
                if is_next:
                    raise InvalidInputError(f"The radio {radio_id} has no next song that can be played")
                raise InvalidInputError(f"The radio {radio_id} has no previous song that can be played")
            await self.start_song(service, radio_id, adjacent[0], adjacent[1], None)
            return await self.build_single_answer(session, radio_id)

    # endregion

    # region The end of a song

    async def end_song(self, radio_id: int, song_id: int) -> None:
        # The work of the timer, with a session of its own: the radio goes on to the next playable entry, or pauses at the
        # start of the last song that sounded. A failure is logged and leaves the radio paused
        async with self.find_lock(radio_id):
            # A radio deleted meanwhile has no state; a change meanwhile paused it or scheduled another timer
            if radio_id not in self.states:
                return
            state = self.states[radio_id]
            if state["song_id"] != song_id or state["is_paused"] or radio_id in self.timers:
                return
            try:
                async with session_factory() as session:
                    await self.go_on_after_song(RadioService(session), radio_id, song_id)
            except Exception:
                logger.exception("The radio %s could not go on after the song %s", radio_id, song_id)
                self.pause_song(radio_id)

    async def go_on_after_song(self, service: RadioService, radio_id: int, song_id: int) -> None:
        # The next song starts at the moment this one ended, not at the moment its timer fired
        adjacent = await service.find_adjacent_playable_song(radio_id, song_id, True)
        if adjacent is None:
            self.pause_at_start(radio_id)
        else:
            state = self.states[radio_id]
            ended_at = state["started_at"] + state["duration"]
            await self.start_song(service, radio_id, adjacent[0], adjacent[1], ended_at)

    # endregion

    # region The queue and the radio

    async def follow_queue(self, session: AsyncSession, radio_id: int) -> None:
        # Songs left the queue: when the one the radio is on changed (its entry was removed) the radio goes on at the new one
        # from the start, as paused as it was; with an empty queue it stops
        async with self.find_lock(radio_id):
            if radio_id not in self.states:
                return
            state = self.states[radio_id]
            current = await RadioService(session).find_current_entries([radio_id])
            song_id = None
            duration = None
            if radio_id in current:
                song_id = current[radio_id][0]
                duration = current[radio_id][1]
            if song_id == state["song_id"]:
                return
            state["song_id"] = song_id
            state["duration"] = duration
            state["position"] = 0
            state["started_at"] = self.read_lead_moment()
            self.cancel_timer(radio_id)
            if duration is None:
                state["is_paused"] = True
            elif not state["is_paused"]:
                self.schedule_state_end(radio_id)
            self.publish_playback(radio_id)
            await get_radio_auto_discover().check_radio(session, radio_id)

    def drop_radios(self, radio_ids: list[int]) -> None:
        # The radios were deleted; their speakers are woken to stop
        for radio_id in radio_ids:
            self.cancel_timer(radio_id)
            self.states.pop(radio_id, None)
            self.locks.pop(radio_id, None)
            get_device_hub().wake_radio(radio_id)

    # endregion


@lru_cache
def get_radio_player() -> RadioPlayer:
    # Process-wide player
    return RadioPlayer()
