import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ..binaries.binary_runner import BinaryRunner
from ..binaries.process_result import ProcessResult
from ..binaries.ytdlp_binaries import YtdlpBinaries
from ..songs.youtube_entry import YoutubeEntry
from ..songs.youtube_reference import VIDEO_URL
from .ytdlp_access import YtdlpAccess
from .ytdlp_failure import YtdlpFailure
from .ytdlp_output_log import YtdlpOutputLog

# Flags of every call that reads information: one JSON per line, the entries of a playlist without opening each video
INFO_FLAGS = ["--dump-json", "--flat-playlist", "--ignore-config"]


class YtdlpClient:
    # The calls to yt-dlp: the videos behind a URL, as they come, and the audio of one video

    def __init__(self, binaries: YtdlpBinaries, access: YtdlpAccess, runner: BinaryRunner) -> None:
        self.binaries = binaries
        self.access = access
        self.runner = runner
        self.failure = YtdlpFailure()
        self.output_log = YtdlpOutputLog()

    async def iterate_entries(self, url: str, settings: dict[str, Any]) -> AsyncIterator[YoutubeEntry]:
        # No line waits more than timeout_seconds; a yt-dlp that stops early or is left goes away
        ytdlp = await self.binaries.prepare_ytdlp(settings["update_interval_hours"])
        args = INFO_FLAGS + await self.access.build_args(settings) + [url]
        process = await self.runner.start(ytdlp, args, None)
        stderr_task = asyncio.create_task(process.stderr.read())
        try:
            while True:
                line = await self.read_line(process, settings["timeout_seconds"])
                if not line:
                    break
                if line.strip():
                    yield YoutubeEntry(json.loads(line))
            await process.wait()
        finally:
            await self.runner.kill_tree(process)
            stderr = self.runner.decode(await stderr_task)
            self.output_log.write(url, stderr)
        self.failure.raise_for_result(ProcessResult(process.returncode, "", stderr))

    async def read_line(self, process: asyncio.subprocess.Process, timeout_seconds: int) -> bytes:
        try:
            return await asyncio.wait_for(process.stdout.readline(), timeout_seconds)
        except TimeoutError as error:
            raise TimeoutError(f"yt-dlp printed nothing in {timeout_seconds} seconds") from error

    async def download_audio(self, video_id: str, cache_dir: Path, settings: dict[str, Any]) -> Path:
        # The best audio as it comes, into a folder of its own; the file service converts it. The last printed line is the file.
        # The SponsorBlock categories of the settings are cut out by yt-dlp, with the ffmpeg of the module's own bin/
        target_dir = cache_dir / video_id
        target_dir.mkdir(parents=True, exist_ok=True)
        ytdlp = await self.binaries.prepare_ytdlp(settings["update_interval_hours"])
        args = [
            "-f",
            "bestaudio/best",
            "--no-playlist",
            "--ignore-config",
            "-o",
            f"{target_dir.as_posix()}/%(id)s.%(ext)s",
            "--print",
            "after_move:filepath",
        ]
        if settings["sponsorblock_categories"]:
            ffmpeg_dir = await self.binaries.prepare_ffmpeg()
            args.extend(["--sponsorblock-remove", ",".join(settings["sponsorblock_categories"])])
            args.extend(["--ffmpeg-location", str(ffmpeg_dir)])
        args.extend(await self.access.build_args(settings))
        args.append(VIDEO_URL + video_id)
        result = await self.runner.run(ytdlp, args, settings["timeout_seconds"], None)
        self.output_log.write(video_id, result.stderr)
        self.failure.raise_for_result(result)
        printed_lines = result.stdout.strip().splitlines()
        return Path(printed_lines[-1].strip())
