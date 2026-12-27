from typing import Any

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.modules.songs.song_hint import SongHint

# The hints the front sends back, as the backend gave them: they are read again and checked, as anything a user sends

# The lengths of the title and the variant of a song
TITLE_MAX_LENGTH = 255
VARIANT_MAX_LENGTH = 20


def read_song_hint(payload: Any) -> SongHint:
    # A song may be named by it: a title and a variant that fit the song, the artists as names, the duration in seconds
    # (whole or with decimals)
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
        if isinstance(song_hint.duration, bool) or not isinstance(song_hint.duration, (int, float)):
            raise InvalidInputError("The duration of the hint is not a number of seconds")
    return song_hint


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
