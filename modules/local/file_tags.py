import re
from pathlib import Path
from typing import Any

import mutagen

# Length of the texts kept from the tags
TEXT_MAX_LENGTH = 255


class FileTags:
    # The tags of an audio file, read with mutagen. A file without tags, or one mutagen cannot read, has none

    def __init__(self, path: Path, file_name: str) -> None:
        self.file_name = file_name
        self.audio = self.read_audio(path)

    def read_audio(self, path: Path) -> Any:
        try:
            return mutagen.File(path, easy=True)
        except mutagen.MutagenError:
            return None

    def get_values(self, key: str) -> list[str]:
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
        if self.audio is None:
            return None
        return round(self.audio.info.length)

    def get_artists(self) -> list[str]:
        return self.get_values("artist")

    def get_album_artist(self) -> str | None:
        return self.get_first("albumartist")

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
