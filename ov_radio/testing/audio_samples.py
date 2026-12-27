from ov_radio.testing.test_environment import TEMP_DIR

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

# Where the scratch folders of the tests are
SCRATCH_DIR = TEMP_DIR / "audio"

# The ffmpeg and ffprobe of this machine (OV_RADIO_FFMPEG_DIR, then the PATH); None when there is none
FFMPEG_DIR = os.environ.get("OV_RADIO_FFMPEG_DIR")
FFMPEG: str | None = shutil.which("ffmpeg", path=FFMPEG_DIR)
FFPROBE: str | None = shutil.which("ffprobe", path=FFMPEG_DIR)
if FFMPEG is None or FFPROBE is None:
    FFMPEG = None
    FFPROBE = None
NO_FFMPEG_REASON = "ffmpeg and ffprobe are not installed here (not in OV_RADIO_FFMPEG_DIR nor in the PATH); they are needed to make real audio files"


def make_audio(path: Path, args: list[str], seconds: float = 1) -> Path:
    # A real tiny file: a sine wave encoded the way args say; the output format comes from the extension of path
    command = [
        FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        *args, str(path),
    ]
    subprocess.run(command, check=True, capture_output=True)
    return path


def make_video_audio(path: Path, audio_args: list[str]) -> Path:
    # A real tiny file with a video stream and an audio one
    command = [
        FFMPEG, "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:v", "mpeg4", *audio_args, str(path),
    ]
    subprocess.run(command, check=True, capture_output=True)
    return path


def make_video_only(path: Path) -> Path:
    # A real tiny file with no audio at all
    command = [
        FFMPEG, "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
        "-c:v", "mpeg4", str(path),
    ]
    subprocess.run(command, check=True, capture_output=True)
    return path


def make_picture(path: Path, size: str) -> Path:
    # A real tiny picture of the size ("32x24"), a plain colour; the format comes from the extension of path
    command = [
        FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=red:s={size}:d=1",
        "-frames:v", "1", str(path),
    ]
    subprocess.run(command, check=True, capture_output=True)
    return path


def probe(path: Path) -> dict[str, Any]:
    # What ffprobe says about the file
    command = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return json.loads(result.stdout)
