from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import (
    ALBUM_KIND,
    ARTIST_KIND,
    PLAYLIST_KIND,
    SONG_KIND,
    make_subsonic_id,
    parse_id_of_kind,
)

ModelT = TypeVar("ModelT", bound=Entity)

SONG_CONTENT_TYPE = "audio/ogg"
SONG_SUFFIX = "opus"
SONG_TYPE = "music"


# region Visibility and lookups

def is_song_visible(song: Song) -> bool:
    # Only the songs in the catalog that the user has not deleted are shown or streamed
    return song.file_status in CATALOG_FILE_STATUSES and song.deleted_at is None


def take_found_model(models: list[ModelT], label: str, number: int) -> ModelT:
    # The model that a lookup by id gave; none is error 70
    if len(models) == 0:
        raise SubsonicError(ERROR_NOT_FOUND, f"{label} {number} not found")
    return models[0]


async def load_visible_song(session: AsyncSession, song_id: int) -> Song:
    song_service = SongService(session)
    songs = await song_service.find_by_ids([song_id])
    song = take_found_model(songs, "Song", song_id)
    if not is_song_visible(song):
        raise SubsonicError(ERROR_NOT_FOUND, f"Song {song_id} not found")
    return song


async def load_visible_song_by_text(session: AsyncSession, song_text: str) -> Song:
    song_id = parse_id_of_kind(song_text, SONG_KIND)
    return await load_visible_song(session, song_id)


async def load_album(session: AsyncSession, album_id: int) -> Album:
    album_service = AlbumService(session)
    albums = await album_service.find_by_ids([album_id])
    return take_found_model(albums, "Album", album_id)


async def load_artist(session: AsyncSession, artist_id: int) -> Artist:
    artist_service = ArtistService(session)
    artists = await artist_service.find_by_ids([artist_id])
    return take_found_model(artists, "Artist", artist_id)


async def load_playlist(session: AsyncSession, playlist_id: int) -> Playlist:
    playlist_service = PlaylistService(session)
    playlists = await playlist_service.find_by_ids([playlist_id])
    return take_found_model(playlists, "Playlist", playlist_id)

# endregion


# region Values

def format_subsonic_time(value: datetime) -> str:
    # The database keeps naive UTC
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def set_when_present(values: dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        values[key] = value


def sum_song_durations(songs: list[Song]) -> int:
    total = 0
    for song in songs:
        if song.duration is not None:
            total = total + song.duration

    # Subsonic counts the seconds of a list in whole numbers
    return round(total)


def get_song_path(song: Song) -> str:
    # The key of the file in its storage, the part of its ref after the storage name
    file_service = get_file_service()
    _, key = file_service.split_ref(song.file)
    return key

# endregion


# region Songs

def get_song_resource(song: Song) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": make_subsonic_id(SONG_KIND, song.id),
        "title": song.title,
        "coverArt": make_subsonic_id(SONG_KIND, song.id),
        "contentType": SONG_CONTENT_TYPE,
        "suffix": SONG_SUFFIX,
        "path": get_song_path(song),
        "isDir": False,
        "type": SONG_TYPE,
        "created": format_subsonic_time(song.created_at),
    }
    set_when_present(values, "size", song.size)

    # Subsonic gives the seconds of a song in whole numbers
    if song.duration is not None:
        values["duration"] = round(song.duration)
    set_when_present(values, "bitRate", song.bit_rate)
    set_when_present(values, "samplingRate", song.sampling_rate)
    set_when_present(values, "channelCount", song.channel_count)
    add_album_fields(values, song)
    add_artist_fields(values, song)
    add_genre_field(values, song)
    replay_gain = build_replay_gain(song)
    if replay_gain:
        values["replayGain"] = replay_gain
    return values


def add_album_fields(values: dict[str, Any], song: Song) -> None:
    # The primary album of the song gives its album, track and disc
    album_song = song.get_primary_album_song()
    if album_song is None:
        return
    album = album_song.album
    values["album"] = album.name
    values["albumId"] = make_subsonic_id(ALBUM_KIND, album.id)
    values["parent"] = make_subsonic_id(ALBUM_KIND, album.id)
    set_when_present(values, "year", album.year)
    set_when_present(values, "track", album_song.track)
    set_when_present(values, "discNumber", album_song.disc)


def add_artist_fields(values: dict[str, Any], song: Song) -> None:
    artist = song.get_primary_artist()
    if artist is None:
        return
    values["artist"] = artist.name
    values["artistId"] = make_subsonic_id(ARTIST_KIND, artist.id)


def add_genre_field(values: dict[str, Any], song: Song) -> None:
    # The first genre of the song in its order
    if not song.genre_songs:
        return
    first_genre_song = song.genre_songs[0]
    values["genre"] = first_genre_song.genre.name


def build_replay_gain(song: Song) -> dict[str, float]:
    replay_gain: dict[str, float] = {}
    if song.replaygain_track_gain is not None:
        replay_gain["trackGain"] = float(song.replaygain_track_gain)
    if song.replaygain_track_peak is not None:
        replay_gain["trackPeak"] = float(song.replaygain_track_peak)
    return replay_gain

# endregion


# region Albums and artists

def get_album_resource(album: Album) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": make_subsonic_id(ALBUM_KIND, album.id),
        "name": album.name,
        "songCount": album.song_count,
        "created": format_subsonic_time(album.created_at),
    }
    if album.cover is not None:
        values["coverArt"] = make_subsonic_id(ALBUM_KIND, album.id)
    set_when_present(values, "year", album.year)
    first_artist = album.get_first_artist()
    if first_artist is not None:
        values["artist"] = first_artist.name
        values["artistId"] = make_subsonic_id(ARTIST_KIND, first_artist.id)
    return values


def get_artist_resource(artist: Artist) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": make_subsonic_id(ARTIST_KIND, artist.id),
        "name": artist.name,
    }
    if artist.image is not None:
        values["coverArt"] = make_subsonic_id(ARTIST_KIND, artist.id)
    return values

# endregion


# region Playlists

def get_playlist_resource(playlist: Playlist, owner_name: str, song_count: int) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": make_subsonic_id(PLAYLIST_KIND, playlist.id),
        "name": playlist.name,
        "owner": owner_name,
        "public": playlist.public,
        "songCount": song_count,
        "created": format_subsonic_time(playlist.created_at),
        "changed": format_subsonic_time(playlist.updated_at),
    }
    if playlist.cover is not None:
        values["coverArt"] = make_subsonic_id(PLAYLIST_KIND, playlist.id)
    return values

# endregion
