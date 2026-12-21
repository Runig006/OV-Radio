import re
from typing import Any

# Genres kept, and the length of the genre column
GENRES_LIMIT = 3
GENRE_MAX_LENGTH = 100
# Length of the texts kept: titles and names
TEXT_MAX_LENGTH = 255

OFFICIAL_STATUS = "Official"
ALBUM_TYPES = ("Album", "EP")
SINGLE = "Single"
# The secondary types of albums that are taken, ranked after the plain albums
SOUNDTRACK = "Soundtrack"
COMPILATION = "Compilation"
# "Various Artists" is a placeholder of compilations, not an artist of the song
VARIOUS_ARTISTS_ID = "89ad4ac3-39f7-470e-963a-56509c546377"
# Ranks of the releases, lower is better; NO_ALBUM_RANK when no release is valid
OWN_ALBUM_RANK = 0
OWN_EP_RANK = 1
OWN_SOUNDTRACK_RANK = 2
OTHERS_ALBUM_RANK = 3
OTHERS_SOUNDTRACK_RANK = 4
OWN_COMPILATION_RANK = 5
OWN_SINGLE_RANK = 6
OTHERS_COMPILATION_RANK = 7
NO_ALBUM_RANK = 8

MUSICBRAINZ_PROVIDER = "musicbrainz.org"
YOUTUBE_PROVIDER = "youtube.com"
SPOTIFY_PROVIDER = "spotify.com"
RECORDING_KEY_TYPE = "recording"
YOUTUBE_KEY_TYPE = "id"
SPOTIFY_TRACK_KEY_TYPE = "track"

# The links of a recording that give an id: the video of a youtube link, the track of a spotify link
YOUTUBE_URL_PATTERNS = (
    re.compile(r"^https?://(?:www\.|m\.|music\.)?youtube\.com/watch\?(?:.*&)?v=(?P<id>[A-Za-z0-9_-]{11})(?:[&#].*)?$"),
    re.compile(r"^https?://youtu\.be/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$"),
    re.compile(r"^https?://(?:www\.)?youtube\.com/shorts/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$"),
)
SPOTIFY_TRACK_URL_PATTERN = re.compile(
    r"^https?://open\.spotify\.com/(?:intl-[a-z-]+/)?track/(?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$"
)
YEAR_PATTERN = re.compile(r"[0-9]{4}")


def cut_text(text: str) -> str:
    return text[:TEXT_MAX_LENGTH]


def parse_year(date: str | None) -> int | None:
    # The first four digits: 2010, 2010-05, 2010-05-01...
    if not date:
        return None
    found = YEAR_PATTERN.search(date)
    if found is None:
        return None
    return int(found.group(0))


def build_link(url: str) -> dict[str, Any] | None:
    # A youtube link gives its video; a spotify link gives its track only, albums and artists are left out
    for pattern in YOUTUBE_URL_PATTERNS:
        found = pattern.fullmatch(url)
        if found is not None:
            return {
                "provider": YOUTUBE_PROVIDER,
                "key_type": YOUTUBE_KEY_TYPE,
                "external_id": found.group("id"),
            }
    found = SPOTIFY_TRACK_URL_PATTERN.fullmatch(url)
    if found is None:
        return None
    return {
        "provider": SPOTIFY_PROVIDER,
        "key_type": SPOTIFY_TRACK_KEY_TYPE,
        "external_id": found.group("id"),
    }


def genre_sort_key(genre: dict[str, Any]) -> tuple[int, str]:
    return (-(genre.get("count") or 0), genre["name"])


def build_artist(artist: dict[str, Any]) -> dict[str, str]:
    return {
        "name": cut_text(artist["name"]),
        "musicbrainz_id": artist["id"],
    }


def get_recording_artist_ids(recording: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for credit in recording.get("artist-credit") or []:
        artist_id = credit["artist"]["id"]
        if artist_id == VARIOUS_ARTISTS_ID:
            continue
        ids.add(artist_id)
    return ids


def is_own_release(release: dict[str, Any], recording_artist_ids: set[str]) -> bool:
    # A release without its own credit is the credit of the recording
    credit = release.get("artist-credit")
    if not credit:
        return True
    for credit_item in credit:
        if credit_item["artist"]["id"] in recording_artist_ids:
            return True
    return False


def rank_album_release(release: dict[str, Any], recording_artist_ids: set[str]) -> int | None:
    # Lower is better; None when the release is not an album to take, a single only when it is own
    if release.get("status") != OFFICIAL_STATUS:
        return None
    group = release.get("release-group")
    if group is None:
        return None
    primary = group.get("primary-type")
    own = is_own_release(release, recording_artist_ids)
    secondary = set(group.get("secondary-types") or [])
    if primary == SINGLE and not secondary and own:
        return OWN_SINGLE_RANK
    if primary not in ALBUM_TYPES:
        return None
    if not secondary:
        if not own:
            return OTHERS_ALBUM_RANK
        if primary == "Album":
            return OWN_ALBUM_RANK
        return OWN_EP_RANK
    if secondary == {SOUNDTRACK}:
        if own:
            return OWN_SOUNDTRACK_RANK
        return OTHERS_SOUNDTRACK_RANK
    if secondary == {COMPILATION} or secondary == {COMPILATION, SOUNDTRACK}:
        if own:
            return OWN_COMPILATION_RANK
        return OTHERS_COMPILATION_RANK
    return None


def album_order_key(release: dict[str, Any], rank: int) -> tuple[int, int, str, str]:
    # The rank, then the releases with a date, the earliest one, then the id of the group
    group = release["release-group"]
    date = group.get("first-release-date") or release.get("date") or ""
    missing_date = 0 if date else 1
    return (rank, missing_date, date, group["id"])


def choose_album_release(recording: dict[str, Any]) -> dict[str, Any] | None:
    # The release taken as the album: the best rank, then the earliest
    artist_ids = get_recording_artist_ids(recording)
    best = None
    best_key = None
    for release in recording.get("releases") or []:
        rank = rank_album_release(release, artist_ids)
        if rank is None:
            continue
        key = album_order_key(release, rank)
        if best_key is None or key < best_key:
            best = release
            best_key = key
    return best


def best_album_rank(recording: dict[str, Any]) -> int:
    artist_ids = get_recording_artist_ids(recording)
    best = NO_ALBUM_RANK
    for release in recording.get("releases") or []:
        rank = rank_album_release(release, artist_ids)
        if rank is not None and rank < best:
            best = rank
    return best


class RecordingInfo:
    # What MusicBrainz says of one recording, from the answer of read_recording

    def __init__(self, recording: dict[str, Any]) -> None:
        self.recording_id = recording["id"]
        self.title = cut_text(recording["title"])
        self.artists = self.build_artists(recording)
        release = choose_album_release(recording)
        self.album = None
        if release is not None:
            self.album = self.build_album(release)
        self.genres = self.build_genres(recording, release)
        self.external_ids = self.build_external_ids(recording)

    def build_artists(self, recording: dict[str, Any]) -> list[dict[str, str]]:
        artists: list[dict[str, str]] = []
        for credit in recording.get("artist-credit") or []:
            if credit["artist"]["id"] == VARIOUS_ARTISTS_ID:
                continue
            artist = build_artist(credit["artist"])
            if artist in artists:
                continue
            artists.append(artist)
        return artists

    def build_album(self, release: dict[str, Any]) -> dict[str, Any]:
        group = release["release-group"]
        date = group.get("first-release-date") or release.get("date")
        disc = None
        track = None
        media = release.get("media") or []
        if media:
            disc = media[0].get("position")
            tracks = media[0].get("tracks") or media[0].get("track") or []
            if tracks:
                track = tracks[0].get("position")
        return {
            "name": cut_text(group["title"]),
            "year": parse_year(date),
            "musicbrainz_id": group["id"],
            "artists": self.build_album_artists(release),
            "disc": disc,
            "track": track,
        }

    def build_album_artists(self, release: dict[str, Any]) -> list[dict[str, str]]:
        # Every artist of the release credit; an empty list is "various artists"
        credit = release.get("artist-credit")
        if not credit:
            return list(self.artists)
        artists: list[dict[str, str]] = []
        for credit_item in credit:
            if credit_item["artist"]["id"] == VARIOUS_ARTISTS_ID:
                continue
            artist = build_artist(credit_item["artist"])
            if artist in artists:
                continue
            artists.append(artist)
        return artists

    def build_genres(self, recording: dict[str, Any], release: dict[str, Any] | None) -> list[str]:
        genres = recording.get("genres") or []
        if not genres and release is not None:
            genres = release["release-group"].get("genres") or []
        if not genres:
            genres = self.first_artist_genres(recording)
        return self.format_genres(genres)

    def first_artist_genres(self, recording: dict[str, Any]) -> list[dict[str, Any]]:
        credit = recording.get("artist-credit") or []
        if not credit:
            return []
        return credit[0]["artist"].get("genres") or []

    def format_genres(self, genres: list[dict[str, Any]]) -> list[str]:
        names: list[str] = []
        for genre in sorted(genres, key=genre_sort_key):
            name = genre["name"][:1].upper() + genre["name"][1:]
            name = name[:GENRE_MAX_LENGTH]
            if name in names:
                continue
            names.append(name)
            if len(names) == GENRES_LIMIT:
                break
        return names

    def build_external_ids(self, recording: dict[str, Any]) -> list[dict[str, Any]]:
        external_ids = [
            {
                "provider": MUSICBRAINZ_PROVIDER,
                "key_type": RECORDING_KEY_TYPE,
                "external_id": recording["id"],
            }
        ]
        for relation in recording.get("relations") or []:
            url = relation.get("url")
            if url is None:
                continue
            link = build_link(url["resource"])
            if link is None:
                continue
            if link in external_ids:
                continue
            external_ids.append(link)
        return external_ids
