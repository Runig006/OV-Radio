import re

from ov_radio.models.song import Song
from ov_radio.modules.songs.song_hint import SongHint

from .name_cleaner import clean_artist, clean_title, fold_name, remove_invisible, split_artists
from .song_clue import SongClue

# Separators between artist and title, as "Artist - Title"; the one found first wins
SEPARATORS = (" - ", " – ", " — ")


def split_title(text: str) -> tuple[str, str] | None:
    visible = remove_invisible(text)
    found_index = -1
    found_separator = ""
    for separator in SEPARATORS:
        index = visible.find(separator)
        if index == -1:
            continue
        if found_index == -1 or index < found_index:
            found_index = index
            found_separator = separator
    if found_index == -1:
        return None
    left = visible[:found_index].strip()
    right = visible[found_index + len(found_separator) :].strip()
    if left == "" or right == "":
        return None
    return left, right


def get_artist_names(song: Song) -> list[str]:
    names = []
    for artist_song in song.artist_songs:
        names.append(artist_song.artist.name)
    return names


def get_hint_artists(hint: SongHint) -> list[str]:
    artists = []
    for artist in hint.artists:
        artists.append(clean_artist(artist))
    return artists


def get_title_text(song: Song, hint: SongHint) -> str:
    return hint.title or song.title


def get_album_name(song: Song, hint: SongHint) -> str | None:
    # The album the song has, as the artists it has; the album the downloader guessed only when the song has none
    album = song.get_primary_album()
    if album is not None:
        return album.name
    return hint.album


def build_song_clues(song: Song) -> list[SongClue]:
    names = get_artist_names(song)
    hint = SongHint.from_info_hint(song.info_hint)
    album = get_album_name(song, hint)
    if names:
        # The song has its own artists: only its own title and artists are searched, never the guesses of the downloader
        own_candidates = [SongClue(clean_title(song.title), names, album)]
        own_candidates.extend(build_split_artist_clues(own_candidates))
        return remove_repeated_clues(own_candidates)

    hint_artists = get_hint_artists(hint)
    title_text = get_title_text(song, hint)
    # The noise at the end goes before the text is split into artist and title
    clean_text = clean_title(title_text)

    candidates = []
    if hint_artists:
        candidates.append(SongClue(clean_title(song.title), hint_artists, album))
    split = split_title(clean_text)
    if split is not None:
        candidates.append(SongClue(clean_title(split[1]), [clean_artist(split[0])], album))
    if hint_artists:
        candidates.append(SongClue(clean_text, hint_artists, album))
    if split is not None:
        candidates.append(SongClue(clean_title(split[0]), [clean_artist(split[1])], album))
    split_artist_clues = build_split_artist_clues(candidates)
    candidates.extend(split_artist_clues)
    return remove_repeated_clues(candidates)


def build_written_clues(song: Song, written: SongHint) -> list[SongClue]:
    # What the user wrote for the search by hand, in place of what the song has: the written title, the one of the song when
    # none is written, and only the artists and the album written. Written artists are searched as the song's own ones
    title = written.title or song.title
    clues = [SongClue(clean_title(title), list(written.artists), written.album)]
    clues.extend(build_split_artist_clues(clues))
    return remove_repeated_clues(clues)


def build_split_artist_clues(clues: list[SongClue]) -> list[SongClue]:
    # "Crush 40 & X - Song" also looks for "Crush 40" and "X" as two artists
    split_clues = []
    for clue in clues:
        names: list[str] = []
        for artist in clue.artists:
            for name in split_artists(artist):
                names.append(name)
        if len(names) > len(clue.artists):
            split_clues.append(SongClue(clue.title, names, clue.album))
    return split_clues


def remove_repeated_clues(candidates: list[SongClue]) -> list[SongClue]:
    seen = set()
    clues = []
    for clue in candidates:
        artist_keys = tuple([fold_name(artist) for artist in clue.artists])
        key = (fold_name(clue.title), artist_keys)
        if key in seen:
            continue
        seen.add(key)
        clues.append(clue)
    return clues
