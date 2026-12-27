from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from decimal import Decimal

import av
import numpy

from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.catalog_samples import create_song, save_song_values

from ..song_decoder import BLOCK_FRAMES, BYTES_PER_FRAME, CHANNELS, SAMPLE_RATE, SongDecoder
from .ramp_audio import make_constant_frames, make_ramp_frames, write_wave_file
from .sendspin_test_case import FILES_DIR, SendspinTestCase


class TestSendspinDecoder(SendspinTestCase):
    # The files of the songs as the blocks the speakers get

    async def read_blocks(self, song_id: int, duration: float, start_frame: int) -> list[bytes]:
        blocks = []
        async with SongDecoder(song_id, duration) as decoder:
            await decoder.open_song(start_frame)
            while True:
                block = await decoder.read_block()
                if not block:
                    return blocks
                blocks.append(block)

    def read_frames(self, blocks: list[bytes]) -> numpy.ndarray:
        return numpy.frombuffer(b"".join(blocks), dtype="<i2").reshape(-1, CHANNELS)

    async def create_constant_song(self, name: str, value: int, seconds: int) -> int:
        write_wave_file(FILES_DIR / f"{name}.wav", make_constant_frames(value, seconds * SAMPLE_RATE))
        return await self.save_song_file(name, f"{name}.wav", seconds)

    async def test_a_song_gives_exactly_the_frames_of_its_duration_cut_or_filled_with_silence(self) -> None:
        short_id = await self.create_ramp_song("Short", 1)
        long_id = await self.create_ramp_song("Long", 2)

        filled = self.read_frames(await self.read_blocks(short_id, 1.55, 0))
        cut = self.read_frames(await self.read_blocks(long_id, 1.0, 0))

        expected = numpy.frombuffer(make_ramp_frames(0, SAMPLE_RATE), dtype="<i2").reshape(-1, CHANNELS)
        self.assertEqual(filled.shape[0], round(1.55 * SAMPLE_RATE))
        self.assertTrue(numpy.array_equal(filled[:SAMPLE_RATE], expected))
        self.assertFalse(filled[SAMPLE_RATE:].any())
        self.assertEqual(cut.shape[0], SAMPLE_RATE)

    async def test_the_blocks_are_a_tenth_of_a_second_and_the_last_one_is_what_is_left(self) -> None:
        song_id = await self.create_ramp_song("Alpha", 2)

        blocks = await self.read_blocks(song_id, 1.55, 0)

        sizes = []
        for block in blocks:
            sizes.append(len(block) // BYTES_PER_FRAME)
        self.assertEqual(sizes, [BLOCK_FRAMES] * 15 + [round(1.55 * SAMPLE_RATE) - 15 * BLOCK_FRAMES])

    async def test_it_starts_at_the_given_frame_to_the_sample(self) -> None:
        song_id = await self.create_ramp_song("Alpha", 8)
        full = numpy.frombuffer(make_ramp_frames(0, 8 * SAMPLE_RATE), dtype="<i2").reshape(-1, CHANNELS)

        for start_frame in (1, 30000, 5 * SAMPLE_RATE + 123):
            frames = self.read_frames(await self.read_blocks(song_id, 8, start_frame))

            self.assertTrue(numpy.array_equal(frames, full[start_frame:]), msg=f"from the frame {start_frame}")

    @unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
    async def test_it_starts_at_the_given_frame_in_a_compressed_file_as_if_it_were_decoded_from_the_start(self) -> None:
        make_audio(FILES_DIR / "sine.opus", ["-c:a", "libopus"], 6)
        song_id = await self.save_song_file("Sine", "sine.opus", 6.0)
        full = self.read_frames(await self.read_blocks(song_id, 6.0, 0))

        for start_frame in (2000, 3 * SAMPLE_RATE + 777):
            frames = self.read_frames(await self.read_blocks(song_id, 6.0, start_frame))

            self.assertTrue(numpy.array_equal(frames, full[start_frame:]), msg=f"from the frame {start_frame}")

    async def test_the_gain_of_the_song_is_applied_as_the_web_player_does_and_is_limited_to_the_samples(self) -> None:
        values = (
            ("Quiet", None, 10000, 10000),
            ("Half", Decimal("-6.0206"), 10000, 5000),
            ("Loud", Decimal("20"), 10000, 32767),
            ("LoudBelow", Decimal("20"), -10000, -32768),
            ("Flat", Decimal("0"), 10000, 10000),
        )
        for name, gain, value, expected in values:
            song_id = await self.create_constant_song(name, value, 1)
            if gain is not None:
                await save_song_values(song_id, {"replaygain_track_gain": gain})

            frames = self.read_frames(await self.read_blocks(song_id, 1, 0))

            self.assertEqual(frames.shape[0], SAMPLE_RATE)
            self.assertTrue(numpy.all(numpy.abs(frames.astype(numpy.int32) - expected) <= 1), msg=name)

    async def test_a_file_that_is_not_audio_and_a_song_without_file_raise_why(self) -> None:
        (FILES_DIR / "broken.wav").write_bytes(b"this is not audio at all")
        broken_id = await self.save_song_file("Broken", "broken.wav", 1.0)
        empty_id = await create_song("Empty")
        await save_song_values(empty_id, {"file": None})

        with self.assertRaises(av.FFmpegError):
            await self.read_blocks(broken_id, 1.0, 0)
        with self.assertRaisesRegex(ValueError, "has no file to play"):
            await self.read_blocks(empty_id, 1.0, 0)


if __name__ == "__main__":
    unittest.main()
