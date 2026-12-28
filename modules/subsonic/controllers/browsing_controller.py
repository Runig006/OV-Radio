from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album import Album
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

from ..protocol.subsonic_call import SubsonicCall
from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import ALBUM_KIND, ARTIST_KIND, parse_id_of_kind
from ..resources.subsonic_lists import list_all_models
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
    # The artists with a song a player can play, in name order, grouped by the first letter of their folded name
    list_filter = {
        "filters": {
            "playable": True,
        },
        "sort": "name",
    }
    artists = await list_all_models(ArtistService(call.session), list_filter)
    artists_by_letter: dict[str, list[dict[str, Any]]] = {}
    for artist in artists:
        letter = get_index_letter(artist.name_searchable)
        if letter not in artists_by_letter:
            artists_by_letter[letter] = []
        artists_by_letter[letter].append(get_artist_resource(artist))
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


async def handle_get_artist_info2(call: SubsonicCall) -> dict[str, Any]:
    # Only what the core has: no biography, and the MBID and links are external ids of the modules, so they are not
    # given; the image already goes as the coverArt of getArtist
    artist_id = parse_id_of_kind(call.get_required_param("id"), ARTIST_KIND)
    await load_artist(call.session, artist_id)
    return {
        "artistInfo2": {},
    }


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


async def handle_get_album_info2(call: SubsonicCall) -> dict[str, Any]:
    # The spec names the element albumInfo, not albumInfo2; OV-Radio keeps no notes for the album
    album_id = parse_id_of_kind(call.get_required_param("id"), ALBUM_KIND)
    await load_album(call.session, album_id)
    return {
        "albumInfo": {},
    }


async def handle_get_song(call: SubsonicCall) -> dict[str, Any]:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return {"song": get_song_resource(song)}


async def handle_get_lyrics(call: SubsonicCall) -> dict[str, Any]:
    # OV-Radio keeps no lyrics; the clients read the 70 as no lyrics for the song
    raise SubsonicError(ERROR_NOT_FOUND, "No lyrics")


def get_index_letter(folded_name: str) -> str:
    # The index of the artists: their first letter, upper case; anything else goes to #
    first = folded_name[:1].upper()
    if first.isalpha():
        return first
    else:
        return NON_LETTER_INDEX


async def list_artist_albums(session: AsyncSession, artist_id: int) -> list[Album]:
    # The albums of the artist with a song a player can play
    list_filter = {
        "filters": {
            "artist_id": artist_id,
            "playable": True,
        },
        "sort": "name",
    }
    return await list_all_models(AlbumService(session), list_filter)


async def list_album_songs(session: AsyncSession, album_id: int) -> list[Song]:
    # The songs of the album in the catalog by track; the list already leaves the deleted ones out
    list_filter = {
        "filters": {
            "album_ids": [album_id],
            "file_statuses": list(CATALOG_FILE_STATUSES),
        },
        "sort": "track",
    }
    return await list_all_models(SongService(session), list_filter)
