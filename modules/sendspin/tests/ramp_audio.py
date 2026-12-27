import wave
from pathlib import Path

import numpy

from ..song_decoder import BYTES_PER_FRAME, CHANNELS, SAMPLE_RATE

# The frames of a song made here say which one they are: the left channel counts up to this, the right one holds how many
# times it counted, plus a step for the number of the song
RAMP_PERIOD = 20011
SONG_STEP = 10000


def make_ramp_frames(song_number: int, frame_count: int) -> bytes:
    indexes = numpy.arange(frame_count)
    left = indexes % RAMP_PERIOD
    right = indexes // RAMP_PERIOD + song_number * SONG_STEP
    frames = numpy.stack([left, right], axis=1)
    return frames.astype("<i2").tobytes()


def make_constant_frames(value: int, frame_count: int) -> bytes:
    frames = numpy.full((frame_count, CHANNELS), value)
    return frames.astype("<i2").tobytes()


def read_frame_numbers(data: bytes) -> tuple[int, int]:
    # The number of the song and the number of the frame of the first frame of a chunk
    first = numpy.frombuffer(data[:BYTES_PER_FRAME], dtype="<i2")
    song_number = int(first[1]) // SONG_STEP
    frame_number = (int(first[1]) % SONG_STEP) * RAMP_PERIOD + int(first[0])
    return song_number, frame_number


def write_wave_file(path: Path, frames: bytes) -> None:
    with wave.open(str(path), "wb") as target:
        target.setnchannels(CHANNELS)
        target.setsampwidth(2)
        target.setframerate(SAMPLE_RATE)
        target.writeframes(frames)
