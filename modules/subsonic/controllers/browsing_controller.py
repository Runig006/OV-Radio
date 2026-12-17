from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album import Album
from ov_radio.models.song import FileStatus, Song
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

from ..protocol.subsonic_call import BATCH_SIZE, SubsonicCall
from ..protocol.subsonic_id import ALBUM_KIND, ARTIST_KIND, parse_id_of_kind
from ..resources.subsonic_resource import (
    get_album_resource,
    get_artist_resource,
    get_song_resource,
    load_album,
    load_artist,
    load_visible_song_by_text,
    sum_song_durations,
)

NON_LETTER_INDEX = "#"


async def handle_get_artists(call: SubsonicCall) -> dict[str, Any]:
    # All the artists in name order, read in batches, grouped by the first letter of their folded name
    artist_service = ArtistService(call.session)
    artists_by_letter: dict[str, list[dict[str, Any]]] = {}
    cursor = None
    while True:
        artists, cursor, _ = await artist_service.list_models("", {}, "name", "asc", cursor, BATCH_SIZE)
        for artist in artists:
            letter = get_index_letter(artist.name_searchable)
            if letter not in artists_by_letter:
                artists_by_letter[letter] = []
            artists_by_letter[letter].append(get_artist_resource(artist))
        if cursor is None:
            break
    indexes: list[dict[str, Any]] = []
    for letter in artists_by_letter:
        index: dict[str, Any] = {
            "name": letter,
            "artist": artists_by_letter[letter],
        }
        indexes.append(index)
    return {
        "artists": {
            "ignoredArticles": "",
            "index": indexes,
        },
    }


async def handle_get_artist(call: SubsonicCall) -> dict[str, Any]:
    artist_id = parse_id_of_kind(call.get_required_param("id"), ARTIST_KIND)
    artist = await load_artist(call.session, artist_id)
    albums = await list_artist_albums(call.session, artist.id)
    values = get_artist_resource(artist)
    values["albumCount"] = len(albums)
    values["album"] = []
    for album in albums:
        values["album"].append(get_album_resource(album))
    return {"artist": values}


async def handle_get_album(call: SubsonicCall) -> dict[str, Any]:
    album_id = parse_id_of_kind(call.get_required_param("id"), ALBUM_KIND)
    album = await load_album(call.session, album_id)
    songs = await list_album_songs(call.session, album.id)
    values = get_album_resource(album)
    values["duration"] = sum_song_durations(songs)
    values["song"] = []
    for song in songs:
        values["song"].append(get_song_resource(song))
    return {"album": values}


async def handle_get_song(call: SubsonicCall) -> dict[str, Any]:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return {"song": get_song_resource(song)}


def get_index_letter(folded_name: str) -> str:
    # The index of the artists: their first letter, upper case; anything else goes to #
    first = folded_name[:1].upper()
    if first.isalpha():
        return first
    else:
        return NON_LETTER_INDEX


async def list_artist_albums(session: AsyncSession, artist_id: int) -> list[Album]:
    album_service = AlbumService(session)
    albums: list[Album] = []
    cursor = None
    while True:
        page, cursor, _ = await album_service.list_models(
            "", {"artist_id": artist_id}, "name", "asc", cursor, BATCH_SIZE
        )
        albums.extend(page)
        if cursor is None:
            break
    return albums


async def list_album_songs(session: AsyncSession, album_id: int) -> list[Song]:
    # The placed songs of the album by track; the list already leaves the deleted ones out
    song_service = SongService(session)
    filters = {
        "album_ids": [album_id],
        "file_statuses": [FileStatus.PLACED],
    }
    songs: list[Song] = []
    cursor = None
    while True:
        page, cursor, _ = await song_service.list_models("", filters, "track", "asc", cursor, BATCH_SIZE)
        songs.extend(page)
        if cursor is None:
            break
    return songs
