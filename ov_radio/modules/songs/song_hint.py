from dataclasses import dataclass, field
from typing import Any


@dataclass
class SongHint:
    # What a module believes of a song, for meta to check. It is stored as the info_hint JSON of the song, and only the
    # keys with a value are written
    title: str | None = None
    artists: list[str] = field(default_factory=list)
    album: str | None = None
    release_date: str | None = None
    isrc: str | None = None

    @classmethod
    def from_info_hint(cls, info_hint: dict[str, Any] | None) -> "SongHint":
        # A song without info_hint has an empty hint
        stored = info_hint or {}
        return cls(
            title=stored.get("title") or None,
            artists=list(stored.get("artists") or []),
            album=stored.get("album") or None,
            release_date=stored.get("release_date") or None,
            isrc=stored.get("isrc") or None,
        )

    def to_info_hint(self) -> dict[str, Any]:
        info_hint: dict[str, Any] = {}
        if self.title:
            info_hint["title"] = self.title
        if self.artists:
            info_hint["artists"] = list(self.artists)
        if self.album:
            info_hint["album"] = self.album
        if self.release_date:
            info_hint["release_date"] = self.release_date
        if self.isrc:
            info_hint["isrc"] = self.isrc
        return info_hint
