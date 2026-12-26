from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from ov_radio.database.sessions import engine, session_factory
from ov_radio.models.radio_song import RadioSong
from ov_radio.models.user import Permission
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.radios.radio_player import RadioPlayer, get_radio_player
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import create_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase

# The titles of the songs, in the order the queue gets them, with their duration; Charlie has no file
DURATIONS = {
    "Alpha": 100,
    "Bravo": 60,
    "Charlie": 80,
    "Delta": 40,
    "Echo": 30,
}
FILE_SIZE = 4000


class FakeClock:
    # The loop time of the player, moved by hand so a test never sleeps
    def __init__(self) -> None:
        self.now = 1000.0

    def read(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def build_playback_message(radio_id: int) -> dict[str, Any]:
    return {
        "kind": "playback",
        "saved": [radio_id],
        "deleted": [],
    }


class TestRadioPlayer(HttpTestCase):
    # One song sounds at a time in each radio, the same for everybody who has the radio open: the server decides, the
    # browsers follow

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        get_radio_player.cache_clear()
        self.addCleanup(get_radio_player.cache_clear)
        self.clock = FakeClock()
        self.player = get_radio_player()
        self.player.read_clock = self.clock.read
        self.addCleanup(self.player.cancel_timers)
        self.owner_id = await self.create_user("owner", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        self.reader_id = await self.create_user("reader", [Permission.LIBRARY_VIEW])
        self.outsider_id = await self.create_user("outsider", [Permission.LIBRARY_VIEW])
        self.song_ids = {}
        for title, duration in DURATIONS.items():
            song_id = await create_song(title)
            self.song_ids[title] = song_id
            values = {
                "duration": duration,
                "size": FILE_SIZE,
            }
            if title != "Charlie":
                values["file"] = f"local://{title.lower()}.opus"
            await save_song_values(song_id, values)
        self.queue = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, self.queue)

    # region Helpers

    async def make_radio(self, titles: list[str], name: str = "Mix") -> int:
        # Made by the owner, shared with the reader to read, with those songs in that order
        await self.log_in("owner")
        item = {
            "name": name,
            "users": [
                {"user_id": self.owner_id, "can_edit": True},
                {"user_id": self.reader_id, "can_edit": False},
            ],
        }
        response = await self.client.post("/radios/save", json=[item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        radio_id = response.json()[0]["id"]
        song_ids = []
        for title in titles:
            song_ids.append(self.song_ids[title])
        if song_ids:
            body = {
                "id": radio_id,
                "song_ids": song_ids,
            }
            response = await self.client.post("/radios/songs/add", json=body)
            self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

    async def control(self, action: str, radio_id: int, **extra: Any) -> httpx.Response:
        body = {"id": radio_id}
        body.update(extra)
        return await self.client.post(f"/radios/playback/{action}", json=body)

    async def read_states(self, radio_ids: list[int]) -> list[dict[str, Any]]:
        response = await self.client.request("QUERY", "/radios/playback", json={"ids": radio_ids})
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()

    async def read_state(self, radio_id: int) -> dict[str, Any]:
        return (await self.read_states([radio_id]))[0]

    async def play_song(self, radio_id: int, title: str) -> dict[str, Any]:
        response = await self.control("play", radio_id, song_id=self.song_ids[title])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()

    async def read_marked_song_ids(self, radio_id: int) -> list[int]:
        statement = select(RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.playing.is_(True))
        statement = statement.order_by(RadioSong.id)
        async with session_factory() as session:
            result = await session.scalars(statement)
            return list(result.all())

    def drain_playback(self) -> list[dict[str, Any]]:
        messages = []
        while not self.queue.empty():
            message = self.queue.get_nowait()
            if message["kind"] == "playback":
                messages.append(message)
        return messages

    async def fire_song_end(self, radio_id: int) -> None:
        # The timer of the radio fires now, and its work runs to the end
        handle = self.player.timers[radio_id]
        handle.cancel()
        self.player.launch_song_end(radio_id, self.player.states[radio_id]["song_id"])
        await asyncio.gather(*self.player.tasks)

    # endregion

    # region The marker

    async def test_the_index_refuses_two_markers_in_a_radio(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        async with session_factory() as session:
            result = await session.scalars(select(RadioSong).where(RadioSong.radio_id == radio_id).order_by(RadioSong.id))
            entries = list(result.all())
            entries[0].playing = True
            await session.commit()
            entries[1].playing = True
            with self.assertRaises(IntegrityError):
                await session.commit()

    async def test_a_radio_without_marker_is_on_its_first_entry_and_adding_songs_writes_none(self) -> None:
        radio_id = await self.make_radio(["Bravo", "Alpha"])

        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], self.song_ids["Bravo"])
        self.assertEqual(state["duration"], 60)
        self.assertEqual(state["position"], 0)
        self.assertTrue(state["is_paused"])
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])
        body = {
            "id": radio_id,
            "song_ids": [self.song_ids["Echo"]],
        }
        await self.client.post("/radios/songs/add", json=body)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])

    async def test_changing_song_moves_the_marker_in_one_transaction(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        # Alpha is the first entry already: playing it is no change of song
        await self.play_song(radio_id, "Alpha")
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])
        await self.play_song(radio_id, "Bravo")
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Bravo"]])

        commits = []

        def count_commit(connection) -> None:
            commits.append(connection)

        event.listen(engine.sync_engine, "commit", count_commit)
        self.addCleanup(event.remove, engine.sync_engine, "commit", count_commit)
        async with session_factory() as session:
            await RadioService(session).move_marker(radio_id, self.song_ids["Alpha"])

        self.assertEqual(len(commits), 1)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Alpha"]])

    async def test_removing_the_marked_entry_moves_the_marker_to_the_next_then_the_previous_then_none(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo", "Charlie"])
        await self.play_song(radio_id, "Bravo")

        response = await self.client.request("DELETE", "/radios/songs/remove", json={"id": radio_id, "song_ids": [self.song_ids["Bravo"]]})
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Charlie"]])

        # Charlie is the last one now
        response = await self.client.request("DELETE", "/radios/songs/remove", json={"id": radio_id, "song_ids": [self.song_ids["Charlie"]]})
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Alpha"]])

        response = await self.client.request("DELETE", "/radios/songs/remove", json={"id": radio_id, "song_ids": [self.song_ids["Alpha"]]})
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])
        state = await self.read_state(radio_id)
        self.assertIsNone(state["song_id"])
        self.assertIsNone(state["duration"])
        self.assertEqual(state["position"], 0)

    async def test_removing_the_song_a_loaded_radio_sounds_goes_on_at_the_next_one_from_the_start(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        await self.play_song(radio_id, "Alpha")
        self.clock.advance(30)
        self.drain_playback()

        await self.client.request("DELETE", "/radios/songs/remove", json={"id": radio_id, "song_ids": [self.song_ids["Alpha"]]})

        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], self.song_ids["Bravo"])
        self.assertEqual(state["position"], 0)
        self.assertFalse(state["is_paused"])
        self.assertEqual(self.drain_playback(), [build_playback_message(radio_id)])

    # endregion

    # region Playing

    async def test_play_pause_and_seek_give_the_positions_of_the_clock(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])

        state = await self.play_song(radio_id, "Alpha")
        self.assertEqual(state["position"], 0)
        self.assertFalse(state["is_paused"])
        self.clock.advance(10)
        self.assertEqual((await self.read_state(radio_id))["position"], 10)

        response = await self.control("pause", radio_id)
        self.assertEqual(response.json()["position"], 10)
        self.assertTrue(response.json()["is_paused"])
        self.clock.advance(50)
        self.assertEqual((await self.read_state(radio_id))["position"], 10)

        response = await self.control("play", radio_id)
        self.assertFalse(response.json()["is_paused"])
        self.clock.advance(5)
        self.assertEqual((await self.read_state(radio_id))["position"], 15)

        response = await self.control("seek", radio_id, position=70)
        self.assertEqual(response.json()["position"], 70)
        self.clock.advance(10)
        self.assertEqual((await self.read_state(radio_id))["position"], 80)

        # Paused, a seek keeps it paused where it was sent
        await self.control("pause", radio_id)
        response = await self.control("seek", radio_id, position=5.5)
        self.assertEqual(response.json()["position"], 5.5)
        self.assertTrue(response.json()["is_paused"])

        for position in (-1, 100, 250):
            response = await self.control("seek", radio_id, position=position)
            self.assertEqual(response.status_code, 422, msg=response.text)

    async def test_the_timer_is_set_at_what_the_song_has_left(self) -> None:
        radio_id = await self.make_radio(["Alpha"])
        loop = asyncio.get_running_loop()

        await self.play_song(radio_id, "Alpha")
        self.assertAlmostEqual(self.player.timers[radio_id].when() - loop.time(), 100, delta=2)
        await self.control("seek", radio_id, position=70)
        self.assertAlmostEqual(self.player.timers[radio_id].when() - loop.time(), 30, delta=2)
        await self.control("pause", radio_id)
        self.assertNotIn(radio_id, self.player.timers)
        await self.control("play", radio_id)
        self.assertAlmostEqual(self.player.timers[radio_id].when() - loop.time(), 30, delta=2)

    async def test_next_and_previous_go_to_the_playable_entry_from_the_start(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo", "Charlie", "Delta"])
        await self.play_song(radio_id, "Bravo")
        self.clock.advance(20)

        response = await self.control("next", radio_id)
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()["song_id"], self.song_ids["Delta"])
        self.assertEqual(response.json()["position"], 0)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Delta"]])

        response = await self.control("next", radio_id)
        self.assertEqual(response.status_code, 422, msg=response.text)

        response = await self.control("previous", radio_id)
        self.assertEqual(response.json()["song_id"], self.song_ids["Bravo"])
        response = await self.control("previous", radio_id)
        self.assertEqual(response.json()["song_id"], self.song_ids["Alpha"])
        response = await self.control("previous", radio_id)
        self.assertEqual(response.status_code, 422, msg=response.text)

    async def test_what_cannot_be_played_or_is_not_in_the_queue_is_refused(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Charlie"])
        empty_id = await self.make_radio([], "Empty")
        await self.play_song(radio_id, "Alpha")

        response = await self.control("play", radio_id, song_id=self.song_ids["Charlie"])
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": f"Song {self.song_ids['Charlie']} cannot be played yet"})
        response = await self.control("play", radio_id, song_id=self.song_ids["Echo"])
        self.assertEqual(response.status_code, 404, msg=response.text)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])
        for action in ("play", "next", "previous"):
            response = await self.control(action, empty_id)
            self.assertEqual(response.status_code, 422, msg=response.text)
        response = await self.control("seek", empty_id, position=0)
        self.assertEqual(response.status_code, 422, msg=response.text)

    # endregion

    # region The end of a song

    async def test_the_timer_goes_on_skipping_what_cannot_be_played_and_pauses_at_the_end(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Charlie", "Delta", "Echo"])
        await self.play_song(radio_id, "Alpha")
        self.drain_playback()

        # Charlie has no file: Delta is next
        self.clock.advance(100)
        await self.fire_song_end(radio_id)
        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], self.song_ids["Delta"])
        self.assertEqual(state["position"], 0)
        self.assertFalse(state["is_paused"])
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Delta"]])
        self.assertEqual(self.drain_playback(), [build_playback_message(radio_id)])

        self.clock.advance(40)
        await self.fire_song_end(radio_id)
        self.assertEqual((await self.read_state(radio_id))["song_id"], self.song_ids["Echo"])

        # Past the last entry it stops at the start of the last song that sounded
        self.clock.advance(30)
        await self.fire_song_end(radio_id)
        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], self.song_ids["Echo"])
        self.assertEqual(state["position"], 0)
        self.assertTrue(state["is_paused"])
        self.assertNotIn(radio_id, self.player.timers)
        self.assertEqual(await self.read_marked_song_ids(radio_id), [self.song_ids["Echo"]])

    async def test_a_timer_that_fired_while_the_song_was_changed_does_nothing(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        await self.play_song(radio_id, "Alpha")
        song_id = self.song_ids["Alpha"]

        # It fired and the radio was seeked before its work took the lock: the song is not over
        async with self.player.find_lock(radio_id):
            self.player.timers[radio_id].cancel()
            self.player.launch_song_end(radio_id, song_id)
            await asyncio.sleep(0)
            self.player.schedule_song_end(radio_id, song_id, 50)
        await asyncio.gather(*self.player.tasks)

        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], song_id)
        self.assertFalse(state["is_paused"])
        self.assertEqual(await self.read_marked_song_ids(radio_id), [])

    async def test_a_failure_of_the_timer_is_logged_and_leaves_the_radio_paused(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        await self.play_song(radio_id, "Alpha")
        self.drain_playback()
        broken = AsyncMock(side_effect=RuntimeError("the database is gone"))

        self.clock.advance(100)
        with patch.object(RadioService, "find_adjacent_playable_song", broken):
            with self.assertLogs("ov_radio.services.radios.radio_player", level="ERROR") as logs:
                await self.fire_song_end(radio_id)

        self.assertIn("RuntimeError: the database is gone", logs.output[0])
        state = await self.read_state(radio_id)
        self.assertTrue(state["is_paused"])
        self.assertEqual(state["song_id"], self.song_ids["Alpha"])
        self.assertEqual(self.drain_playback(), [build_playback_message(radio_id)])

    async def test_a_new_player_comes_back_paused_at_the_start_of_the_marked_song(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo", "Delta"])
        await self.play_song(radio_id, "Bravo")
        self.clock.advance(20)
        self.player.cancel_timers()

        # A restart: the memory is gone, the marker is not
        get_radio_player.cache_clear()
        restarted = get_radio_player()
        self.assertIsNot(restarted, self.player)
        self.assertIsInstance(restarted, RadioPlayer)
        restarted.read_clock = self.clock.read
        self.addCleanup(restarted.cancel_timers)

        state = await self.read_state(radio_id)
        self.assertEqual(state["song_id"], self.song_ids["Bravo"])
        self.assertEqual(state["position"], 0)
        self.assertTrue(state["is_paused"])
        self.assertEqual(restarted.timers, {})

    # endregion

    # region Access

    async def test_readers_get_403_on_the_controls_and_outsiders_404_on_everything(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo"])
        controls = (
            ("play", {"song_id": self.song_ids["Alpha"]}),
            ("pause", {}),
            ("seek", {"position": 3}),
            ("next", {}),
            ("previous", {}),
        )

        await self.log_in("reader")
        self.assertEqual((await self.read_state(radio_id))["song_id"], self.song_ids["Alpha"])
        for action, extra in controls:
            response = await self.control(action, radio_id, **extra)
            self.assertEqual(response.status_code, 403, msg=action)

        await self.log_in("outsider")
        response = await self.client.request("QUERY", "/radios/playback", json={"ids": [radio_id]})
        self.assertEqual(response.status_code, 404)
        for action, extra in controls:
            response = await self.control(action, radio_id, **extra)
            self.assertEqual(response.status_code, 404, msg=action)

        # A public radio is read by everybody, and still controlled by its editors only
        await self.log_in("owner")
        response = await self.client.post("/radios/mode", json={"id": radio_id, "mode": "public"})
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.log_in("outsider")
        self.assertEqual((await self.read_state(radio_id))["radio_id"], radio_id)
        response = await self.control("pause", radio_id)
        self.assertEqual(response.status_code, 403)

    async def test_the_state_of_several_radios_comes_in_the_order_of_the_ids_with_one_query(self) -> None:
        first_id = await self.make_radio(["Alpha"], "First")
        second_id = await self.make_radio(["Bravo", "Delta"], "Second")
        empty_id = await self.make_radio([], "Empty")
        await self.play_song(second_id, "Delta")
        # A restart: the three radios are read from their markers
        self.player.cancel_timers()
        get_radio_player.cache_clear()
        restarted = get_radio_player()
        restarted.read_clock = self.clock.read
        self.addCleanup(restarted.cancel_timers)

        statements = []

        def count_statement(connection, cursor, statement, parameters, context, executemany) -> None:
            if "radio_songs" in statement:
                statements.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count_statement)
        self.addCleanup(event.remove, engine.sync_engine, "before_cursor_execute", count_statement)
        states = await self.read_states([second_id, empty_id, first_id])

        self.assertEqual(len(statements), 1, msg=statements)
        self.assertEqual([state["radio_id"] for state in states], [second_id, empty_id, first_id])
        self.assertEqual([state["song_id"] for state in states], [self.song_ids["Delta"], None, self.song_ids["Alpha"]])
        self.assertEqual([state["duration"] for state in states], [40, None, 100])

    # endregion

    # region Announcements and deletion

    async def test_every_change_of_the_playback_publishes_playback_with_the_radio_id(self) -> None:
        radio_id = await self.make_radio(["Alpha", "Bravo", "Delta"])
        self.drain_playback()
        expected = [build_playback_message(radio_id)]

        await self.play_song(radio_id, "Alpha")
        self.assertEqual(self.drain_playback(), expected)
        await self.control("seek", radio_id, position=10)
        self.assertEqual(self.drain_playback(), expected)
        await self.control("pause", radio_id)
        self.assertEqual(self.drain_playback(), expected)
        await self.control("play", radio_id)
        self.assertEqual(self.drain_playback(), expected)
        await self.control("next", radio_id)
        self.assertEqual(self.drain_playback(), expected)
        await self.control("previous", radio_id)
        self.assertEqual(self.drain_playback(), expected)
        await self.fire_song_end(radio_id)
        self.assertEqual(self.drain_playback(), expected)
        await self.client.request("DELETE", "/radios/songs/remove", json={"id": radio_id, "song_ids": [self.song_ids["Bravo"]]})
        self.assertEqual(self.drain_playback(), expected)

        # Reading changes nothing
        await self.read_state(radio_id)
        self.assertEqual(self.drain_playback(), [])

    async def test_deleting_a_radio_drops_its_timer_and_its_state(self) -> None:
        radio_id = await self.make_radio(["Alpha"])
        await self.play_song(radio_id, "Alpha")
        self.assertIn(radio_id, self.player.timers)

        response = await self.client.request("DELETE", "/radios/delete", json={"ids": [radio_id]})

        self.assertEqual(response.status_code, 204, msg=response.text)
        self.assertNotIn(radio_id, self.player.timers)
        self.assertNotIn(radio_id, self.player.states)

    async def test_the_shutdown_cancels_every_timer(self) -> None:
        radio_id = await self.make_radio(["Alpha"])
        await self.play_song(radio_id, "Alpha")
        handle = self.player.timers[radio_id]

        self.player.cancel_timers()

        self.assertTrue(handle.cancelled())
        self.assertEqual(self.player.timers, {})

    # endregion
