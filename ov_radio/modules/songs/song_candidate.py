from dataclasses import dataclass
from typing import Any


@dataclass
class SongCandidate:
    # A recording a module found for a song by hand, for the user to choose: its external id of one of the EXTERNAL_KEYS of
    # the module; the length is in seconds
    provider: str
    key_type: str
    external_id: str
    title: str
    artists: list[str]
    album: str | None
    year: int | None
    duration: float | None
    note: str | None

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "SongCandidate":
        # A candidate as find_song_candidates answered it, back from the user; its url is only for showing it
        return cls(
            provider=values["provider"],
            key_type=values["key_type"],
            external_id=values["external_id"],
            title=values["title"],
            artists=list(values["artists"]),
            album=values["album"],
            year=values["year"],
            duration=values["duration"],
            note=values["note"],
        )
