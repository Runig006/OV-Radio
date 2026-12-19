import ov_radio.testing.test_environment  # noqa: F401

import shutil
import subprocess
import unittest
import uuid
from pathlib import Path

import av

from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, SCRATCH_DIR

from ..audio.silence_cutter import SilenceCutter

# Seconds a measured length may be off: the download is Opus, in frames of 20 ms, and the edges of a sine are not silent
# at once
TOLERANCE_SECONDS = 0.1


def make_padded_audio(path: Path, parts: list[tuple[str, float]]) -> Path:
    # A real file made of the parts in order, each silence or a sine wave of its seconds, encoded to Opus in WebM like a
    # download of YouTube
    command = [FFMPEG, "-v", "error", "-y"]
    for kind, seconds in parts:
        source = f"anullsrc=r=48000:cl=stereo:d={seconds}"
        if kind == "tone":
            source = f"sine=frequency=440:sample_rate=48000:duration={seconds},aformat=channel_layouts=stereo"
        command.extend(["-f", "lavfi", "-i", source])
    inputs = "".join(f"[{index}:a]" for index in range(len(parts)))
    command.extend(["-filter_complex", f"{inputs}concat=n={len(parts)}:v=0:a=1", "-c:a", "libopus", str(path)])
    subprocess.run(command, check=True, capture_output=True)
    return path


def measure_seconds(path: Path) -> float:
    with av.open(str(path)) as source:
        return source.duration / av.time_base


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestSilenceCutter(unittest.IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.work_dir = SCRATCH_DIR / f"silence-{uuid.uuid4().hex}"
        self.work_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.cutter = SilenceCutter()

    async def test_the_silence_at_the_start_and_at_the_end_goes(self) -> None:
        # Like song 387: a little silence before the music, a long dead end card after it
        path = make_padded_audio(self.work_dir / "video.webm", [("silence", 2), ("tone", 4), ("silence", 15)])

        cut = await self.cutter.cut(path)

        self.assertEqual(cut.suffix, ".flac")
        self.assertFalse(path.exists())
        self.assertAlmostEqual(measure_seconds(cut), 4, delta=TOLERANCE_SECONDS)

    async def test_a_silence_inside_the_song_stays(self) -> None:
        parts = [("silence", 1), ("tone", 2), ("silence", 3), ("tone", 2), ("silence", 5)]
        path = make_padded_audio(self.work_dir / "video.webm", parts)

        cut = await self.cutter.cut(path)

        self.assertAlmostEqual(measure_seconds(cut), 7, delta=TOLERANCE_SECONDS)
