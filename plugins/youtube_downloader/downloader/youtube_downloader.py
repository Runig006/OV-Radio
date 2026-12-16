import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any, ClassVar

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.memory_models.song_info import SongInfo
from ov_radio.models.song import SongOrigin
from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.module_error import ModuleError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.modules.base.setting_definition import SettingDefinition
from ov_radio.modules.base.temporary_error import TemporaryError
from ov_radio.modules.downloaders.downloader import Downloader
from ov_radio.modules.downloaders.search_result import SearchResult
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.song_intake import SongIntake

from ..ytdlp.ytdlp_access import YtdlpAccess
from ..ytdlp.ytdlp_binaries import YtdlpBinaries
from ..ytdlp.ytdlp_failure import raise_for_failure
from .youtube_reference import build_url, parse_reference
from .youtube_tracks import YoutubeTracks

SOURCE_TYPE = "youtube"


class YouTubeDownloader(Downloader):
    # Downloader over the yt-dlp binary: lists what a ref holds, downloads what the system does not know yet and
    # hands each file to the song intake. yt-dlp is never a Python dependency.
    TYPE: ClassVar[str] = SOURCE_TYPE
    OPTIONS: ClassVar[list[SettingDefinition]] = []

    def __init__(
        self,
        context: ModuleContext,
        binaries: YtdlpBinaries,
        access: YtdlpAccess,
        tracks: YoutubeTracks,
        session_factory: async_sessionmaker,
        work_dir: Path,
    ) -> None:
        self.context = context
        self.binaries = binaries
        self.access = access
        self.tracks = tracks
        self.session_factory = session_factory
        self.work_dir = work_dir

    def parse(self, text: str) -> dict[str, Any] | None:
        return parse_reference(text)

    async def download(self, ref: dict[str, Any], target_dir: Path, settings: dict[str, Any]) -> Path:
        ytdlp = await self.binaries.prepare_binary(settings)

        # Arguments and access (cookies, JavaScript runtime, PO tokens); the best audio is downloaded as it is, the system converts it
        args = [
            "-f", "bestaudio",
            "--no-playlist",
            "--ignore-config",
            "--no-warnings",
            "-o", f"{target_dir.as_posix()}/%(id)s.%(ext)s",
            "--print", "after_move:filepath",
        ]
        args += await self.access.build_args(settings)
        args.append(build_url(ref))

        # Run, the last printed line is the file
        result = await self.context.run_binary(ytdlp, args, settings["timeout_seconds"])
        raise_for_failure(result)
        printed_lines = result.stdout.strip().splitlines()
        if not printed_lines:
            raise PermanentError("yt-dlp did not print the path of the file")
        path = Path(printed_lines[-1].strip())
        if not path.is_file():
            raise PermanentError(f"yt-dlp printed {path} but the file does not exist")
        return path

    async def add_entry(self, key: str, ref: dict[str, Any], info: SongInfo, origin: SongOrigin, settings: dict[str, Any]) -> int:
        # The file is downloaded into a folder of its own, which always goes away
        entry_dir = self.work_dir / uuid.uuid4().hex
        await asyncio.to_thread(entry_dir.mkdir, parents=True)
        try:
            path = await self.download(ref, entry_dir, settings)
            async with self.session_factory() as session:
                return await SongIntake(session).add(SOURCE_TYPE, key, ref, path, info, origin, self.context.name)
        finally:
            await asyncio.to_thread(shutil.rmtree, entry_dir, True)

    def summarize_failures(self, failures: list[tuple[str, Exception]]) -> ModuleError:
        # One error for the whole sync, for last_error; temporary only when every failure was
        parts: list[str] = []
        all_temporary = True
        for key, error in failures:
            parts.append(f"{key}: {error}")
            if not isinstance(error, TemporaryError):
                all_temporary = False
        message = f"{len(failures)} entries failed: " + "; ".join(parts)
        if all_temporary:
            return TemporaryError(message)
        return PermanentError(message)

    async def sync(self, source: dict[str, Any], playlist_id: int | None, settings: dict[str, Any]) -> None:
        # The entries of the ref; a video or playlist that does not exist raises NotFoundError
        entries = await self.tracks.list_entries(source["ref"], settings)
        if playlist_id is None:
            origin = SongOrigin.SINGLE_DOWNLOAD
        else:
            origin = SongOrigin.PLAYLIST_SYNC

        # A known song is only found; a new one that is available is downloaded and added; one entry that fails does not stop the rest
        song_ids: list[int] = []
        failures: list[tuple[str, Exception]] = []
        for entry in entries:
            try:
                async with self.session_factory() as session:
                    song_id = await SongIntake(session).find(SOURCE_TYPE, entry.key)
                if song_id is None:
                    if not entry.available:
                        continue
                    song_id = await self.add_entry(entry.key, entry.ref, entry.info, origin, settings)
                song_ids.append(song_id)
            except Exception as error:
                if isinstance(error, TemporaryError):
                    self.context.logger.warning("Entry %s failed: %s", entry.key, error)
                else:
                    self.context.logger.warning("Entry %s failed: %s", entry.key, error, exc_info=error)
                failures.append((entry.key, error))

        # What the source holds now goes into the playlist
        if playlist_id is not None:
            async with self.session_factory() as session:
                await PlaylistService(session).apply_source(playlist_id, source["id"], song_ids, True)

        if failures:
            raise self.summarize_failures(failures)

    async def search(self, query: str, limit: int, settings: dict[str, Any]) -> list[SearchResult]:
        entries = await self.tracks.search_entries(query, limit, settings)
        results: list[SearchResult] = []
        for entry in entries:
            if entry.available:
                results.append(SearchResult(ref=entry.ref, info=entry.info))
        return results
