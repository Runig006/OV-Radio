import json
from typing import Any

from ov_radio.memory_models.album_credit import AlbumCredit
from ov_radio.memory_models.artist_credit import ArtistCredit
from ov_radio.memory_models.song_info import SongInfo
from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.permanent_error import PermanentError

from ..youtube_entry import YoutubeEntry
from ..ytdlp.ytdlp_access import YtdlpAccess
from ..ytdlp.ytdlp_binaries import YtdlpBinaries
from ..ytdlp.ytdlp_failure import raise_for_failure
from .youtube_reference import VIDEO_ID_KEY, build_url

# Flags of every call that reads information: one JSON per line, no playlist expansion
INFO_FLAGS = ["--dump-json", "--flat-playlist", "--no-warnings", "--ignore-config"]

# Titles yt-dlp gives to entries of a playlist it cannot read
UNAVAILABLE_TITLES = ("[Private video]", "[Deleted video]")


class YoutubeTracks:
    # Lists the videos behind a ref or a search with the flat playlist of yt-dlp

    def __init__(self, context: ModuleContext, binaries: YtdlpBinaries, access: YtdlpAccess) -> None:
        self.context = context
        self.binaries = binaries
        self.access = access

    def build_info(self, entry: dict[str, Any]) -> SongInfo:
        # YouTube Music gives track and artist: those are read out of the video, the rest is only the raw title
        duration = entry.get("duration")
        if duration is not None:
            duration = round(duration)
        title = entry.get("title")
        if not (entry.get("track") and entry.get("artist")):
            return SongInfo(duration=duration, raw=title, trust="raw")

        album = None
        if entry.get("album"):
            album = AlbumCredit(name=entry["album"], year=entry.get("release_year"))
        return SongInfo(
            title=entry["track"],
            artists=[ArtistCredit(name=entry["artist"], role="main", is_primary=True)],
            album=album,
            duration=duration,
            raw=title,
            trust="parsed",
        )

    def build_entry(self, entry: dict[str, Any]) -> YoutubeEntry | None:
        # Without an id there is nothing to tell the song by
        if not entry.get("id"):
            self.context.logger.warning("Skipped an entry without id: %s", entry.get("title"))
            return None
        available = entry.get("title") not in UNAVAILABLE_TITLES
        if not available:
            self.context.logger.warning("Unavailable entry: %s", entry["id"])
        return YoutubeEntry(
            key=entry["id"],
            ref={VIDEO_ID_KEY: entry["id"]},
            info=self.build_info(entry),
            available=available,
        )

    def parse_entries(self, output: str) -> list[YoutubeEntry]:
        # One JSON object per line
        entries: list[YoutubeEntry] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError as error:
                raise PermanentError(f"yt-dlp printed something that is not JSON: {line[:200]}") from error
            built = self.build_entry(entry)
            if built is not None:
                entries.append(built)
        return entries

    async def read_info(self, target: str, settings: dict[str, Any]) -> list[YoutubeEntry]:
        # Url or ytsearch query, same flags
        ytdlp = await self.binaries.prepare_binary(settings)
        args = [*INFO_FLAGS, *await self.access.build_args(settings), target]
        result = await self.context.run_binary(ytdlp, args, settings["timeout_seconds"])
        raise_for_failure(result)
        return self.parse_entries(result.stdout)

    async def list_entries(self, ref: dict[str, Any], settings: dict[str, Any]) -> list[YoutubeEntry]:
        # A video gives one entry, a playlist gives many; a video or playlist that does not exist is a NotFoundError
        return await self.read_info(build_url(ref), settings)

    async def search_entries(self, query: str, limit: int, settings: dict[str, Any]) -> list[YoutubeEntry]:
        return await self.read_info(f"ytsearch{limit}:{query}", settings)
