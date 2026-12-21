from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.playlist import Playlist
from ov_radio.models.song import Song
from ov_radio.services.crud.playlist_service import PlaylistService

from ..protocol.subsonic_call import BATCH_SIZE, SubsonicCall
from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import PLAYLIST_KIND, parse_id_of_kind
from ..resources.subsonic_lists import list_all_models
from ..resources.subsonic_resource import (
    get_playlist_resource,
    get_song_resource,
    is_song_visible,
    load_playlist,
    sum_song_durations,
)


async def handle_get_playlists(call: SubsonicCall) -> dict[str, Any]:
    # The playlists shared with the user and the public ones of the others
    list_filter = {
        "filters": {
            "visible_to_user_id": call.get_user().id,
        },
        "sort": "name",
    }
    visible_playlists = await list_all_models(PlaylistService(call.session), list_filter)
    playlists: list[dict[str, Any]] = []
    for playlist in visible_playlists:
        playlists.append(get_playlist_resource(playlist, read_owner_name(playlist), playlist.song_count))
    return {
        "playlists": {
            "playlist": playlists,
        },
    }


async def handle_get_playlist(call: SubsonicCall) -> dict[str, Any]:
    # The entries in playlist order; a private playlist not shared with the user is not found
    user = call.get_user()
    playlist_id = parse_id_of_kind(call.get_required_param("id"), PLAYLIST_KIND)
    playlist = await load_playlist(call.session, playlist_id)
    if not playlist.public and not is_shared_with(playlist, user.id):
        raise SubsonicError(ERROR_NOT_FOUND, f"Playlist {playlist_id} not found")
    songs = await list_playlist_songs(call.session, playlist.id)
    values = get_playlist_resource(playlist, read_owner_name(playlist), len(songs))
    values["duration"] = sum_song_durations(songs)
    values["entry"] = []
    for song in songs:
        values["entry"].append(get_song_resource(song))
    return {"playlist": values}


def is_shared_with(playlist: Playlist, user_id: int) -> bool:
    for playlist_user in playlist.playlist_users:
        if playlist_user.user_id == user_id:
            return True
    return False


def read_owner_name(playlist: Playlist) -> str:
    # Subsonic has one owner: the first editor; a playlist always has one
    for playlist_user in playlist.playlist_users:
        if playlist_user.can_edit:
            return playlist_user.user_name or ""
    return ""


async def list_playlist_songs(session: AsyncSession, playlist_id: int) -> list[Song]:
    # The visible songs of the playlist in its order, read in batches
    playlist_service = PlaylistService(session)
    songs: list[Song] = []
    cursor = None
    while True:
        page, cursor, _ = await playlist_service.list_songs(playlist_id, cursor, BATCH_SIZE)
        for song in page:
            if is_song_visible(song):
                songs.append(song)
        if cursor is None:
            break
    return songs
