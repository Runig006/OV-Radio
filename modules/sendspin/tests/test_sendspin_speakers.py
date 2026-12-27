from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
import unittest
from functools import partial
from unittest.mock import patch

from ..song_decoder import SAMPLE_RATE, SongDecoder
from .sendspin_test_case import FILES_DIR, WAIT_SECONDS, SendspinTestCase
from .speaker_player import SpeakerPlayer
from .test_sendspin_playing import (
    SHORT_SECONDS,
    SONG_SECONDS,
    build_chunk_table,
    has_reached_frame,
    has_restarted,
)

SPEAKERS_LOGGER = "ov_radio_loaded_modules.sendspin.speakers"
OUTPUT_LOGGER = "ov_radio_loaded_modules.sendspin.radio_output"

# Microseconds of audio the output keeps ahead in the test of the slow machine, and what the slow block takes in seconds
SHORT_BUFFER_US = 300_000
STALL_SECONDS = 0.8


def has_volume_command(player: SpeakerPlayer, volume: int) -> bool:
    return volume in player.volume_commands


def has_output_delay(player: SpeakerPlayer, output_delay_ms: int) -> bool:
    return player.client.output_delay_ms == output_delay_ms


class TestSendspinSpeakers(SendspinTestCase):
    # The connections to the speakers: which ones are connected, what is sent to them and what is heard from them

    async def make_found_player(self, name: str, volume: int = 50) -> SpeakerPlayer:
        player = await self.make_player(name, volume)
        await self.find_player(player)
        return player

    # region Which speakers are connected

    async def test_only_the_speakers_a_radio_wants_are_connected(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        kitchen = await self.make_found_player("kitchen")
        garden = await self.make_found_player("garden")

        await self.put_in_radio(kitchen, radio_id)
        await self.wait_for_speaker(kitchen)

        self.assertTrue(kitchen.client.connected)
        self.assertEqual(garden.dial_count, 0)
        self.assertFalse(garden.client.connected)

    async def test_a_speaker_that_refuses_is_logged_once_and_dialed_again_without_blocking_the_others(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        kitchen = await self.make_found_player("kitchen")
        garden = await self.make_found_player("garden")
        kitchen.is_refusing = True

        with self.assertLogs(SPEAKERS_LOGGER, level="WARNING") as logs:
            await self.put_in_radio(kitchen, radio_id)
            await self.put_in_radio(garden, radio_id)
            await self.wait_for_speaker(garden)
            await kitchen.wait_for_dials(3)
            kitchen.is_refusing = False
            await self.wait_for_speaker(kitchen)

        self.assertEqual(len(logs.records), 1)
        self.assertIn("kitchen", logs.records[0].getMessage())
        self.assertTrue(kitchen.client.connected)

    # endregion

    # region Volume and output delay

    async def test_the_volume_the_core_has_is_sent_and_what_the_speaker_says_back_is_not_taken_as_a_change(self) -> None:
        radio_id = await self.create_radio("Mix", [await self.create_ramp_song("Alpha", SHORT_SECONDS)])
        speaker = await self.make_found_player("kitchen", 50)

        await self.put_in_radio(speaker, radio_id, volume=40)
        await speaker.wait_until(partial(has_volume_command, speaker, 40), WAIT_SECONDS)
        await self.wait_for_heard_volume(40)

        self.assertEqual(speaker.volume_commands, [40])
        self.assertEqual(self.hub_volumes, [])
        self.assertEqual((await self.find_device_row(speaker)).volume, 40)

    async def test_a_volume_the_core_lacks_is_taken_from_the_speaker_and_a_turn_of_its_knob_is_reported(self) -> None:
        radio_id = await self.create_radio("Mix", [await self.create_ramp_song("Alpha", SHORT_SECONDS)])
        speaker = await self.make_found_player("kitchen", 50)

        await self.put_in_radio(speaker, radio_id)
        await self.wait_for_hub_volume("kitchen", 50)
        self.assertEqual((await self.find_device_row(speaker)).volume, 50)
        self.assertEqual(speaker.volume_commands, [])

        await speaker.turn_volume(30)
        await self.wait_for_hub_volume("kitchen", 30)

        self.assertEqual((await self.find_device_row(speaker)).volume, 30)
        self.assertEqual(speaker.volume_commands, [])

    async def test_a_turn_of_the_knob_replaces_the_volume_the_core_had_and_is_not_sent_back(self) -> None:
        radio_id = await self.create_radio("Mix", [await self.create_ramp_song("Alpha", SHORT_SECONDS)])
        speaker = await self.make_found_player("kitchen", 50)
        await self.put_in_radio(speaker, radio_id, volume=40)
        await speaker.wait_until(partial(has_volume_command, speaker, 40), WAIT_SECONDS)
        await self.wait_for_heard_volume(40)

        await speaker.turn_volume(25)
        await self.wait_for_hub_volume("kitchen", 25)

        self.assertEqual(speaker.volume_commands, [40])
        self.assertEqual(self.module.speakers.speakers_by_key["kitchen"].volume, 25)
        self.assertEqual((await self.find_device_row(speaker)).volume, 25)

    async def test_a_volume_not_done_yet_does_not_overwrite_the_one_of_the_core(self) -> None:
        radio_id = await self.create_radio("Mix", [await self.create_ramp_song("Alpha", SHORT_SECONDS)])
        speaker = await self.make_found_player("kitchen", 50)
        speaker.is_holding_orders = True

        await self.put_in_radio(speaker, radio_id, volume=40)
        await speaker.wait_until(partial(has_volume_command, speaker, 40), WAIT_SECONDS)
        await speaker.turn_volume(50)
        await speaker.turn_volume(40)
        await self.wait_for_heard_volume(40)

        self.assertEqual(self.hub_volumes, [])
        self.assertEqual((await self.find_device_row(speaker)).volume, 40)

    async def test_an_output_delay_the_core_has_is_sent_and_one_it_does_not_have_is_left_to_the_speaker(self) -> None:
        radio_id = await self.create_radio("Mix", [await self.create_ramp_song("Alpha", SHORT_SECONDS)])
        set_speaker = await self.make_found_player("kitchen")
        free_speaker = await self.make_found_player("garden")

        await self.put_in_radio(set_speaker, radio_id, output_delay_ms=120)
        await self.put_in_radio(free_speaker, radio_id)
        await set_speaker.wait_until(partial(has_output_delay, set_speaker, 120), WAIT_SECONDS)
        await self.wait_for_speaker(free_speaker)

        self.assertEqual(set_speaker.output_delay_commands, [120])
        self.assertEqual(free_speaker.output_delay_commands, [])
        self.assertEqual(free_speaker.client.output_delay_ms, 0)

    # endregion

    # region Files and machines

    async def test_a_file_that_cannot_be_read_is_logged_and_the_next_state_plays(self) -> None:
        (FILES_DIR / "broken.wav").write_bytes(b"this is not audio at all")
        broken_id = await self.save_song_file("Broken", "broken.wav", SHORT_SECONDS)
        good_id = await self.create_ramp_song("Good", SHORT_SECONDS)
        radio_id = await self.create_radio("Mix", [broken_id, good_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)

        with self.assertLogs(OUTPUT_LOGGER, level="ERROR") as logs:
            await self.play_radio(radio_id, broken_id)
            output = self.module.outputs_by_radio_id[radio_id]
            await asyncio.gather(output.feed_task, return_exceptions=True)

        self.assertEqual(len(logs.records), 1)
        self.assertIsNotNone(logs.records[0].exc_info)
        self.assertEqual(speaker.chunks, [])
        playback = await self.play_radio(radio_id, good_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)
        self.check_chunk_times(build_chunk_table(speaker), {0: playback["started_at"]})

    async def test_a_block_that_comes_out_late_starts_again_where_the_radio_is(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        original_read_block = SongDecoder.read_block
        counter = {"blocks": 0}

        async def read_block_with_a_stall(decoder: SongDecoder) -> bytes:
            counter["blocks"] += 1
            if counter["blocks"] == 5:
                await asyncio.sleep(STALL_SECONDS)
            return await original_read_block(decoder)

        with patch("ov_radio_loaded_modules.sendspin.radio_output.BUFFER_US", SHORT_BUFFER_US):
            with patch.object(SongDecoder, "read_block", read_block_with_a_stall):
                playback = await self.play_radio(radio_id)
                await speaker.wait_until(partial(has_restarted, speaker, 0), WAIT_SECONDS)
                first_index = speaker.restart_indexes[-1]
                await speaker.wait_until(partial(has_reached_frame, speaker, 0, 3 * SAMPLE_RATE, first_index), WAIT_SECONDS)

        table = build_chunk_table(speaker, first_index)
        self.check_chunk_times(table, {0: playback["started_at"]})
        self.assertGreater(table[0]["frame_number"], int(STALL_SECONDS * SAMPLE_RATE))

    async def test_stopping_the_module_leaves_no_task_alive(self) -> None:
        song_id = await self.create_ramp_song("Alpha", SONG_SECONDS)
        radio_id = await self.create_radio("Mix", [song_id])
        speaker = await self.make_speaker_in_radio("kitchen", radio_id)
        await self.play_radio(radio_id)
        await speaker.wait_until(partial(has_reached_frame, speaker, 0, SAMPLE_RATE), WAIT_SECONDS)

        await self.stop_module()
        await speaker.stop()
        self.players.remove(speaker)

        self.assertEqual(self.module.tasks, set())
        self.assertEqual(self.module.outputs_by_radio_id, {})
        others = []
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                others.append(task)
        self.assertEqual(others, [])


if __name__ == "__main__":
    unittest.main()
