from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
import unittest
from functools import partial

from ov_radio.database.sessions import session_factory
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.services.crud.radio_service import RadioService

from ..song_decoder import BYTES_PER_FRAME, SAMPLE_RATE
from .ramp_audio import read_frame_numbers
from .sendspin_test_case import WAIT_SECONDS, SendspinTestCase
from .speaker_player import SpeakerPlayer

SONG_SECONDS = 8
SHORT_SECONDS = 2
LONG_SECONDS = 12


def build_chunk_table(player: SpeakerPlayer, first_index: int = 0) -> list[dict[str, int]]:
    # What the player got from the chunk at first_index on: the song and the frame of the song each chunk starts at, how
    # many frames it has and the time of the server it is for
    table = []
    for server_time_us, data in player.chunks[first_index:]:
        song_number, frame_number = read_frame_numbers(data)
        entry = {
            "song_number": song_number,
            "frame_number": frame_number,
            "frame_count": len(data) // BYTES_PER_FRAME,
            "server_time_us": server_time_us,
        }
        table.append(entry)
    return table


def has_reached_frame(player: SpeakerPlayer, song_number: int, frame_number: int, first_index: int = 0) -> bool:
    # True when the player has the audio of the song up to that frame
    for entry in build_chunk_table(player, first_index):
        if entry["song_number"] == song_number and entry["frame_number"] + entry["frame_count"] >= frame_number:
            return True
    return False


def has_song(player: SpeakerPlayer, song_number: int, first_index: int) -> bool:
    for entry in build_chunk_table(player, first_index):
        if entry["song_number"] == song_number:
            return True
    return False


def has_restarted(player: SpeakerPlayer, restart_count: int) -> bool:
    # True when the stream of the player was cleared or ended after that many times
    return len(player.restart_indexes) > restart_count


def find_first_index(player: SpeakerPlayer, song_number: int, first_index: int) -> int:
    # The place in the chunks of the first one of the song
    for offset, entry in enumerate(build_chunk_table(player, first_index)):
        if entry["song_number"] == song_number:
            return first_index + offset
    raise LookupError(f"The player got nothing of the song {song_number}")


class TestSendspinPlaying(SendspinTestCase):
    # The audio the speakers get, played by real players of the client part of the library and driven the way the app
    # drives it: the radios change and the DeviceHub tells the module

    async def test_the_sample_at_second_p_comes_with_the_time_started_at_plus_p(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)

        playback = await self.play_radio(radio_id)

        total_frames = SHORT_SECONDS * SAMPLE_RATE
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, total_frames), WAIT_SECONDS)
        table = build_chunk_table(speaker)
        self.check_chunk_times(table, {0: playback["started_at"]})
        self.check_no_gap_or_overlap(table)
        self.assertLess(table[0]["frame_number"], SAMPLE_RATE // 2)
        self.assertGreaterEqual(table[-1]["frame_number"] + table[-1]["frame_count"], total_frames)
        self.assertLess(table[-1]["frame_number"], total_frames)

    async def test_a_speaker_that_joins_in_the_middle_comes_in_at_the_point_the_radio_is(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        first = await self.make_speaker_in_radio("kitchen", radio_id)
        playback = await self.play_radio(radio_id)
        await first.wait_until(partial(has_reached_frame, first, 0, SAMPLE_RATE), WAIT_SECONDS)

        second = await self.make_player("garden")
        await self.find_player(second)
        await self.put_in_radio(second, radio_id)
        await self.wait_for_speaker(second)
        await second.wait_until(partial(has_reached_frame, second, 0, 3 * SAMPLE_RATE), WAIT_SECONDS)

        second_table = build_chunk_table(second)
        self.check_chunk_times(second_table, {0: playback["started_at"]})
        self.assertGreater(second_table[0]["frame_number"], build_chunk_table(first)[0]["frame_number"])
        first_time_by_frame = {}
        for entry in build_chunk_table(first):
            first_time_by_frame[entry["frame_number"]] = entry["server_time_us"]
        for entry in second_table:
            self.assertEqual(first_time_by_frame[entry["frame_number"]], entry["server_time_us"])

    async def test_two_speakers_get_the_same_audio_with_the_same_times(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        first = await self.make_speaker_in_radio("kitchen", radio_id)
        second = await self.make_speaker_in_radio("garden", radio_id)

        playback = await self.play_radio(radio_id)

        total_frames = SHORT_SECONDS * SAMPLE_RATE
        await first.wait_until(partial(has_reached_frame, first, 0, total_frames), WAIT_SECONDS)
        await second.wait_until(partial(has_reached_frame, second, 0, total_frames), WAIT_SECONDS)
        self.check_chunk_times(build_chunk_table(first), {0: playback["started_at"]})
        self.assertEqual(first.chunks, second.chunks)

    async def test_the_next_song_goes_on_in_the_same_stream_and_the_sync_after_it_restarts_nothing(self) -> None:
        first_id = await self.create_ramp_song("Alpha", SHORT_SECONDS)
        second_id = await self.create_ramp_song("Bravo", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [first_id, second_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        playback = await self.play_radio(radio_id)
        total_frames = SHORT_SECONDS * SAMPLE_RATE
        await speaker.wait_until(partial(has_reached_frame, speaker, 1, total_frames), WAIT_SECONDS)

        table = build_chunk_table(speaker)
        second_started_at = playback["started_at"] + SHORT_SECONDS
        started_at_by_song = {
            0: playback["started_at"],
            1: second_started_at,
        }
        self.check_chunk_times(table, started_at_by_song)
        self.check_no_gap_or_overlap(table)

        # The radio changes to the second song by itself, and the speakers are synced to it
        while True:
            await self.wait_for_playback_message()
            state = await self.read_playback(radio_id)
            if state["song_id"] == second_id:
                break
        await self.wait_for_sync()

        self.assertEqual(speaker.stream_start_count, 1)
        self.assertEqual(speaker.stream_clear_count, 0)
        self.assertEqual(build_chunk_table(speaker), table)
        self.assertAlmostEqual(state["started_at"], second_started_at, delta=0.01)

    async def test_a_next_that_changed_without_a_call_is_the_one_that_follows(self) -> None:
        first_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        second_id = await self.create_ramp_song("Bravo", SHORT_SECONDS)
        third_id = await self.create_ramp_song("Charlie", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [first_id, second_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        playback = await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE // 2), WAIT_SECONDS)

        # The queue changes with no call to the module: the first song is far from its end
        async with session_factory() as session:
            service = RadioService(session)
            await service.remove_songs(radio_id, [second_id])
            await service.add_songs(radio_id, [third_id], RadioSongOrigin.HAND)
        await speaker.wait_until(partial(has_song, speaker, 2, 0), WAIT_SECONDS)

        table = build_chunk_table(speaker)
        third_started_at = playback["started_at"] + SONG_SECONDS
        started_at_by_song = {
            0: playback["started_at"],
            2: third_started_at,
        }
        self.check_chunk_times(table, started_at_by_song)
        self.check_no_gap_or_overlap(table)
        self.assertFalse(has_song(speaker, 1, 0))

    async def test_a_skip_drops_what_is_buffered_and_starts_the_new_song_where_the_radio_is(self) -> None:
        first_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        second_id = await self.create_ramp_song("Bravo", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [first_id, second_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)
        first_index = len(speaker.chunks)
        clear_count = speaker.stream_clear_count + speaker.stream_end_count

        playback = await self.skip_radio(radio_id)

        await speaker.wait_until(partial(has_reached_frame, speaker, 1, SAMPLE_RATE, first_index), WAIT_SECONDS)
        table = build_chunk_table(speaker, first_index)
        self.assertGreater(speaker.stream_clear_count + speaker.stream_end_count, clear_count)
        new_table = build_chunk_table(speaker, find_first_index(speaker, 1, first_index))
        self.check_chunk_times(new_table, {1: playback["started_at"]})
        self.assertEqual({entry["song_number"] for entry in new_table}, {1})
        self.assertLess(new_table[0]["frame_number"], SAMPLE_RATE)

    async def test_a_seek_starts_again_at_the_second_the_radio_is_at(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)
        restart_count = len(speaker.restart_indexes)
        seek_frame = 5 * SAMPLE_RATE

        playback = await self.seek_radio(radio_id, 5)

        await speaker.wait_until(partial(has_restarted, speaker, restart_count), WAIT_SECONDS)
        first_index = speaker.restart_indexes[-1]
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, seek_frame + SAMPLE_RATE, first_index), WAIT_SECONDS)
        table = build_chunk_table(speaker, first_index)
        self.check_chunk_times(table, {0: playback["started_at"]})
        self.assertGreaterEqual(table[0]["frame_number"], seek_frame)
        self.assertLess(table[0]["frame_number"], seek_frame + SAMPLE_RATE // 2)

    async def test_a_pause_is_silence_at_once_and_a_resume_goes_on_from_where_it_was(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)

        paused = await self.pause_radio(radio_id)

        self.assertGreaterEqual(speaker.stream_end_count, 1)
        chunk_count = len(speaker.chunks)
        await asyncio.sleep(0.3)
        self.assertEqual(len(speaker.chunks), chunk_count)
        self.assertTrue(paused["is_paused"])
        self.assertIn(speaker.name, self.module.speakers.speakers_by_key)
        self.assertIsNotNone(self.module.speakers.find_connected_client(speaker.name))

        resumed = await self.play_radio(radio_id)

        paused_frame = round(paused["position"] * SAMPLE_RATE)
        is_resumed = partial(has_reached_frame, speaker, 0, paused_frame + SAMPLE_RATE, chunk_count)
        await speaker.wait_until(is_resumed, WAIT_SECONDS)
        table = build_chunk_table(speaker, chunk_count)
        self.check_chunk_times(table, {0: resumed["started_at"]})
        self.assertGreaterEqual(table[0]["frame_number"], paused_frame)
        self.assertLess(table[0]["frame_number"], paused_frame + SAMPLE_RATE // 2)

    async def test_a_speaker_that_goes_to_another_radio_stops_sounding_the_first_one(self) -> None:
        first_song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        second_song_id = await self.create_ramp_song("Bravo", SONG_SECONDS)
        first_radio_id = await self.create_radio("One", [first_song_id])
        second_radio_id = await self.create_radio("Two", [second_song_id])
        speaker = await self.make_speaker_in_radio("kitchen", first_radio_id)
        await self.play_radio(first_radio_id)
        second_playback = await self.play_radio(second_radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)
        first_index = len(speaker.chunks)

        await self.put_in_radio(speaker, second_radio_id)

        await speaker.wait_until(partial(has_reached_frame, speaker, 1, SAMPLE_RATE, first_index), WAIT_SECONDS)
        table = build_chunk_table(speaker, find_first_index(speaker, 1, first_index))
        self.check_chunk_times(table, {1: second_playback["started_at"]})
        self.assertEqual({entry["song_number"] for entry in table}, {1})
        self.assertNotIn(first_radio_id, self.module.outputs_by_radio_id)

    async def test_two_speakers_that_swap_radios_swap_what_they_sound(self) -> None:
        first_song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        second_song_id = await self.create_ramp_song("Bravo", SONG_SECONDS)
        first_radio_id = await self.create_radio("One", [first_song_id])
        second_radio_id = await self.create_radio("Two", [second_song_id])
        kitchen = await self.make_speaker_in_radio("kitchen", first_radio_id)
        garden = await self.make_speaker_in_radio("garden", second_radio_id)
        first_playback = await self.play_radio(first_radio_id)
        second_playback = await self.play_radio(second_radio_id)
        await kitchen.wait_until(partial(has_reached_frame, kitchen, 0, SAMPLE_RATE), WAIT_SECONDS)
        await garden.wait_until(partial(has_reached_frame, garden, 1, SAMPLE_RATE), WAIT_SECONDS)
        kitchen_index = len(kitchen.chunks)
        garden_index = len(garden.chunks)

        await self.put_in_radio(kitchen, second_radio_id)
        await self.put_in_radio(garden, first_radio_id)

        await kitchen.wait_until(partial(has_reached_frame, kitchen, 1, SAMPLE_RATE, kitchen_index), WAIT_SECONDS)
        await garden.wait_until(partial(has_reached_frame, garden, 0, SAMPLE_RATE, garden_index), WAIT_SECONDS)
        kitchen_table = build_chunk_table(kitchen, find_first_index(kitchen, 1, kitchen_index))
        garden_table = build_chunk_table(garden, find_first_index(garden, 0, garden_index))
        self.check_chunk_times(kitchen_table, {1: second_playback["started_at"]})
        self.check_chunk_times(garden_table, {0: first_playback["started_at"]})
        self.assertEqual({entry["song_number"] for entry in kitchen_table}, {1})
        self.assertEqual({entry["song_number"] for entry in garden_table}, {0})

    async def test_a_speaker_that_goes_and_comes_back_sounds_again_where_the_radio_is(self) -> None:
        for way in ("goodbye", "unavailable", "cut"):
            for has_company in (False, True):
                with self.subTest(way=way, has_company=has_company):
                    await self.check_speaker_comes_back(way, has_company)

    async def check_speaker_comes_back(self, way: str, has_company: bool) -> None:
        # A ramp has numbers for a few songs only, so each case starts from the first one
        self.song_number = 0
        song_number = 0
        name = f"{way} {has_company}"
        song_id = await self.create_ramp_song(name, LONG_SECONDS)
        radio_id = await self.create_radio(name, [song_id])
        speaker = await self.make_speaker_in_radio(name, radio_id)
        company = None
        if has_company:
            company = await self.make_speaker_in_radio(f"{name} company", radio_id)
        playback = await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, song_number, SAMPLE_RATE), WAIT_SECONDS)

        if way == "goodbye":
            await speaker.say_goodbye()
        elif way == "unavailable":
            await speaker.say_available(False)
        else:
            speaker.cut_connection()
        await self.wait_for_speaker_gone(speaker)
        first_index = len(speaker.chunks)
        if way == "unavailable":
            await speaker.say_available(True)
        await self.wait_for_speaker(speaker)

        # What it gets once it is back is for the times of the radio, up to the end of the song
        total_frames = LONG_SECONDS * SAMPLE_RATE
        is_at_end = partial(has_reached_frame, speaker, song_number, total_frames, first_index)
        await speaker.wait_until(is_at_end, WAIT_SECONDS)
        table = build_chunk_table(speaker, first_index)
        self.check_chunk_times(table, {song_number: playback["started_at"]})
        self.check_no_gap_or_overlap(table)

        # The other speaker of the radio did not notice
        if company is not None:
            await company.wait_until(partial(has_reached_frame, company, song_number, total_frames), WAIT_SECONDS)
            self.check_no_gap_or_overlap(build_chunk_table(company))
            self.assertEqual(company.stream_start_count, 1)
        await self.put_in_radio(speaker, None)

    async def test_an_empty_list_of_speakers_stops_and_disconnects(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)

        await self.put_in_radio(speaker, None)

        await speaker.wait_until(speaker.is_disconnected, WAIT_SECONDS)
        self.assertGreaterEqual(speaker.stream_end_count, 1)
        self.assertEqual(self.module.outputs_by_radio_id, {})


if __name__ == "__main__":
    unittest.main()
