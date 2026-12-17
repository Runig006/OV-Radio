import re
from dataclasses import dataclass

from .subsonic_error import ERROR_NOT_FOUND, SubsonicError

# Kinds of the ids: the prefix tells the entity, so a song id never reads as an album id
SONG_KIND = "so"
ALBUM_KIND = "al"
ARTIST_KIND = "ar"
PLAYLIST_KIND = "pl"
KNOWN_KINDS: tuple[str, ...] = (SONG_KIND, ALBUM_KIND, ARTIST_KIND, PLAYLIST_KIND)

ID_SEPARATOR = "-"
NUMBER_PATTERN = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class SubsonicId:
    kind: str
    number: int


def make_subsonic_id(kind: str, number: int) -> str:
    return f"{kind}{ID_SEPARATOR}{number}"


def parse_subsonic_id(text: str) -> SubsonicId:
    # An id that is not kind-number is error 70, as Subsonic answers an id it does not find
    kind, _, raw_number = text.partition(ID_SEPARATOR)
    if kind not in KNOWN_KINDS or NUMBER_PATTERN.fullmatch(raw_number) is None:
        raise SubsonicError(ERROR_NOT_FOUND, f"Bad id: {text}")
    return SubsonicId(kind=kind, number=int(raw_number))


def parse_id_of_kind(text: str, kind: str) -> int:
    subsonic_id = parse_subsonic_id(text)
    if subsonic_id.kind != kind:
        raise SubsonicError(ERROR_NOT_FOUND, f"Bad id: {text}")
    return subsonic_id.number
