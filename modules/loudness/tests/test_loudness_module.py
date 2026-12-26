from ov_radio.modules.module_context import ModuleContext
from ov_radio.testing.test_environment import TEMP_DIR

import shutil
import unittest
from decimal import Decimal
from pathlib import Path

from ov_radio.database.sessions import session_factory
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.catalog_samples import create_song, find_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..loudness_module import SILENCE_COMMENT

MODULE_DIR = Path(__file__).resolve().parents[1]
SETTINGS: dict[str, str] = {}

# The files of the songs, in the local storage of the tests
FILES_KEY = "loudness"
FILES_DIR = TEMP_DIR / "storage" / FILES_KEY

# The sine of make_audio is at 1/8 of the full scale: about -21.8 LUFS, so about +3.8 dB to reach -18
SINE_GAIN = 3.8
SINE_PEAK = 0.125
GAIN_DELTA = 0.5
PEAK_DELTA = 0.02
SINE_SECONDS = 3

OPUS_ARGS = ["-c:a", "libopus"]
SILENT_ARGS = ["-af", "volume=0", "-c:a", "libopus"]


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestLoudnessModule(ModuleTestCase):
    # Real Opus files in the local storage, measured by FFmpeg
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        shutil.rmtree(FILES_DIR, ignore_errors=True)
        FILES_DIR.mkdir(parents=True)

    async def create_song_with_file(self, name: str, args: list[str]) -> int:
        make_audio(FILES_DIR / name, args, SINE_SECONDS)
        song_id = await create_song(name)
        await save_song_values(song_id, {"file": f"local://{FILES_KEY}/{name}"})
        return song_id

    async def process(self, song_ids: list[int]) -> dict[int, str]:
        async with session_factory() as session:
            # The songs that failed, by id, with the error
            processed = await self.module.process_songs(song_ids, ModuleContext(session, SETTINGS, {}, None))
            return processed.failed

    async def test_the_gain_brings_the_song_to_the_reference(self) -> None:
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)

        error_by_song_id = await self.process([song_id])

        song = await find_song(song_id)
        self.assertEqual(error_by_song_id, {})
        self.assertAlmostEqual(float(song.replaygain_track_gain), SINE_GAIN, delta=GAIN_DELTA)
        self.assertAlmostEqual(float(song.replaygain_track_peak), SINE_PEAK, delta=PEAK_DELTA)
        self.assertIsNone(song.module_comments)

    async def test_a_song_with_a_gain_keeps_it(self) -> None:
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)
        await save_song_values(song_id, {"replaygain_track_gain": Decimal("-5.20")})

        error_by_song_id = await self.process([song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual((await find_song(song_id)).replaygain_track_gain, Decimal("-5.20"))

    async def test_a_gain_set_while_the_file_is_measured_stays(self) -> None:
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)
        await save_song_values(song_id, {"replaygain_track_gain": Decimal("-5.20")})

        async with session_factory() as session:
            await self.module.save_loudness(song_id, (-21.8, SINE_PEAK), session)

        self.assertEqual((await find_song(song_id)).replaygain_track_gain, Decimal("-5.20"))

    async def test_a_silent_file_gets_no_gain_and_says_why(self) -> None:
        song_id = await self.create_song_with_file("silent.opus", SILENT_ARGS)

        await self.process([song_id])

        song = await find_song(song_id)
        self.assertIsNone(song.replaygain_track_gain)
        self.assertEqual(song.module_comments, {"loudness": SILENCE_COMMENT})

    async def test_a_measure_takes_out_only_its_own_old_comment(self) -> None:
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)
        comments = {
            "loudness": SILENCE_COMMENT,
            "musicbrainz": "Not sure",
        }
        await save_song_values(song_id, {"module_comments": comments})

        await self.process([song_id])

        song = await find_song(song_id)
        self.assertIsNotNone(song.replaygain_track_gain)
        self.assertEqual(song.module_comments, {"musicbrainz": "Not sure"})

    async def test_a_blocked_song_is_not_measured(self) -> None:
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)
        await save_song_values(song_id, {"block_meta": True})

        error_by_song_id = await self.process([song_id])

        song = await find_song(song_id)
        self.assertEqual(error_by_song_id, {})
        self.assertIsNone(song.replaygain_track_gain)

    async def test_a_missing_file_fails_only_its_song(self) -> None:
        missing_id = await create_song("Missing")
        await save_song_values(missing_id, {"file": f"local://{FILES_KEY}/missing.opus"})
        song_id = await self.create_song_with_file("sine.opus", OPUS_ARGS)

        error_by_song_id = await self.process([missing_id, song_id])

        self.assertEqual(list(error_by_song_id.keys()), [missing_id])
        self.assertIsNotNone((await find_song(song_id)).replaygain_track_gain)
        self.assertIsNone((await find_song(missing_id)).replaygain_track_gain)
