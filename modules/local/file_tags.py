import re
from pathlib import Path
from typing import Any

import av
import mutagen

# Length of the texts kept from the tags
TEXT_MAX_LENGTH = 255

# The names FFmpeg gives the tags of each key when mutagen has none: the first non empty one counts
FALLBACK_KEYS = {
    "title": ("title",),
    "artist": ("artist",),
    "album": ("album",),
    "albumartist": ("album_artist", "album artist"),
    "genre": ("genre",),
    "date": ("date", "year", "wm/year"),
    "tracknumber": ("track",),
    "discnumber": ("disc",),
    "isrc": ("isrc", "tsrc", "wm/isrc"),
}


class FileTags:
    # The tags of an audio file: read with mutagen, and when mutagen gives nothing (wav, aiff, wma, and some others) with
    # the metadata and the duration FFmpeg gives. A file without tags, or one neither can read, has none

    def __init__(self, path: Path, file_name: str) -> None:
        self.file_name = file_name
        self.audio = self.read_audio(path)
        self.ffmpeg_metadata, self.ffmpeg_duration = self.read_ffmpeg(path)

    def read_audio(self, path: Path) -> Any:
        try:
            return mutagen.File(path, easy=True)
        except mutagen.MutagenError:
            return None

    def read_ffmpeg(self, path: Path) -> tuple[dict[str, str], int | None]:
        # The metadata of the first audio stream, then the one of the container where a key is missing; keys lowercased
        metadata: dict[str, str] = {}
        try:
            with av.open(str(path)) as container:
                audio_streams = container.streams.audio
                if len(audio_streams) > 0:
                    self.add_metadata(metadata, audio_streams[0].metadata)
                self.add_metadata(metadata, container.metadata)
                return metadata, container.duration
        except av.FFmpegError:
            return {}, None

    def add_metadata(self, target: dict[str, str], source: dict[str, str]) -> None:
        for key, value in source.items():
            lower_key = key.lower()
            if lower_key not in target:
                target[lower_key] = value

    def get_values(self, key: str) -> list[str]:
        values = self.read_mutagen_values(key)
        if values:
            return values
        return self.read_ffmpeg_values(key)

    def read_mutagen_values(self, key: str) -> list[str]:
        if self.audio is None or self.audio.tags is None:
            return []
        values = self.audio.get(key)
        if values is None:
            return []
        texts = []
        for value in values:
            text = str(value).strip()
            if text == "":
                continue
            texts.append(text[:TEXT_MAX_LENGTH])
        return texts

    def read_ffmpeg_values(self, key: str) -> list[str]:
        for fallback_key in FALLBACK_KEYS[key]:
            value = self.ffmpeg_metadata.get(fallback_key, "")
            text = value.strip()
            if text != "":
                return [text[:TEXT_MAX_LENGTH]]
        return []

    def get_first(self, key: str) -> str | None:
        values = self.get_values(key)
        if not values:
            return None
        return values[0]

    def get_number(self, key: str) -> int | None:
        # The number before the slash of "3/12"; 0 means none
        text = self.get_first(key)
        if text is None:
            return None
        digits = text.split("/")[0].strip()
        if not digits.isdecimal():
            return None
        number = int(digits)
        if number == 0:
            return None
        return number

    def build_title(self) -> str:
        title = self.get_first("title")
        if title is not None:
            return title
        return Path(self.file_name).stem.strip()[:TEXT_MAX_LENGTH]

    def build_duration(self) -> int | None:
        if self.audio is not None:
            return round(self.audio.info.length)
        if self.ffmpeg_duration is None:
            return None
        return round(self.ffmpeg_duration / av.time_base)

    def get_artists(self) -> list[str]:
        return self.get_values("artist")

    def get_album_artists(self) -> list[str]:
        return self.get_values("albumartist")

    def get_album(self) -> str | None:
        return self.get_first("album")

    def get_genres(self) -> list[str]:
        return self.get_values("genre")

    def get_year(self) -> int | None:
        # The first four digits of the date: 2010, 2010-05-01...
        date = self.get_first("date")
        if date is None:
            return None
        found = re.search(r"[0-9]{4}", date)
        if found is None:
            return None
        return int(found.group(0))

    def get_track(self) -> int | None:
        return self.get_number("tracknumber")

    def get_disc(self) -> int | None:
        return self.get_number("discnumber")

    def build_info_hint(self) -> dict[str, Any]:
        # What the file says of itself, only what it has
        hint = {}
        title = self.get_first("title")
        if title is not None:
            hint["title"] = title
        artists = self.get_artists()
        if artists:
            hint["artists"] = artists
        album = self.get_album()
        if album is not None:
            hint["album"] = album
        year = self.get_year()
        if year is not None:
            hint["release_date"] = str(year)
        isrc = self.get_first("isrc")
        if isrc is not None:
            hint["isrc"] = isrc
        return hint
