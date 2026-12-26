from typing import Any

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.song_hint import SongHint

# The hints the front sends back, as the backend gave them: they are read again and checked, as anything a user sends

# The lengths of the title and the variant of a song, and of the name of an album
TITLE_MAX_LENGTH = 255
VARIANT_MAX_LENGTH = 20


def read_song_hint(payload: Any) -> SongHint:
    # A song may be named by it: a title and a variant that fit the song, the artists as names, the duration in seconds
    try:
        song_hint = SongHint.from_payload(payload)
    except (KeyError, TypeError, AttributeError) as error:
        raise InvalidInputError(f"The hint is not a song hint: {error}") from error
    check_title(song_hint.title)
    if song_hint.variant is not None:
        if not isinstance(song_hint.variant, str) or len(song_hint.variant) > VARIANT_MAX_LENGTH:
            raise InvalidInputError(f"The variant of the hint is not a text of at most {VARIANT_MAX_LENGTH} characters")
    check_artists(payload["artists"])
    if song_hint.duration is not None:
        if isinstance(song_hint.duration, bool) or not isinstance(song_hint.duration, int):
            raise InvalidInputError("The duration of the hint is not a number of seconds")
    return song_hint


def read_album_hint(payload: Any) -> AlbumHint:
    # An album: a name that fits an album, the artists as names, the year a number
    try:
        album_hint = AlbumHint.from_payload(payload)
    except (KeyError, TypeError, AttributeError) as error:
        raise InvalidInputError(f"The album is not an album hint: {error}") from error
    check_title(album_hint.title)
    check_artists(payload["artists"])
    if album_hint.year is not None:
        if isinstance(album_hint.year, bool) or not isinstance(album_hint.year, int):
            raise InvalidInputError("The year of the album is not a number")
    return album_hint


def check_title(title: Any) -> None:
    if not isinstance(title, str) or not title.strip():
        raise InvalidInputError("The hint has no title")
    if len(title) > TITLE_MAX_LENGTH:
        raise InvalidInputError(f"The title of the hint has more than {TITLE_MAX_LENGTH} characters")


def check_artists(artists: Any) -> None:
    if not isinstance(artists, list):
        raise InvalidInputError("The artists of the hint are not a list")
    for artist in artists:
        if not isinstance(artist, str):
            raise InvalidInputError("An artist of the hint is not a name")
