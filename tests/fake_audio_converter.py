import os
from pathlib import Path


class FakeAudioConverter:
    # Stands in for AudioConverter where the test files are not real audio: a .webm (what the fake yt-dlp downloads)
    # only gets the .opus name the staging backend of the tests accepts, any other file is left as it is.
    # It remembers what it was asked.
    converted: list[Path] = []
    bitrates: list[str] = []

    def __init__(self, locator: object, bitrate: str) -> None:
        self.bitrate = bitrate

    async def normalize(self, path: Path) -> Path:
        FakeAudioConverter.converted.append(path)
        FakeAudioConverter.bitrates.append(self.bitrate)
        if path.suffix != ".webm":
            return path
        final = path.with_suffix(".opus")
        os.replace(path, final)
        return final
