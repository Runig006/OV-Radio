from dataclasses import dataclass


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
    duration: int | None
    note: str | None
