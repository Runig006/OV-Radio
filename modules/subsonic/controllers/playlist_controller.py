from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.playlist import Playlist
from ov_radio.models.song import Song
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.user_service import UserService

from ..protocol.subsonic_call import BATCH_SIZE, SubsonicCall
from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import PLAYLIST_KIND, parse_id_of_kind
from ..resources.subsonic_resource import (
    get_playlist_resource,
    get_song_resource,
    is_song_visible,
    load_playlist,
    sum_song_durations,
)


async def handle_get_playlists(call: SubsonicCall) -> dict[str, Any]:
    # The playlists of the user and the public ones of the others, read in batches from the whole list
    user = call.get_user()
    playlist_service = PlaylistService(call.session)
    visible_playlists: list[Playlist] = []
    cursor = None
    while True:
        page, cursor, _ = await playlist_service.list_models("", {}, "name", "asc", cursor, BATCH_SIZE)
        for playlist in page:
            if playlist.user_id == user.id or playlist.public:
                visible_playlists.append(playlist)
        if cursor is None:
            break
    owner_names = await read_owner_names(call.session, visible_playlists)
    playlists: list[dict[str, Any]] = []
    for playlist in visible_playlists:
        owner_name = owner_names[playlist.user_id]
        playlists.append(get_playlist_resource(playlist, owner_name, playlist.song_count))
    return {
        "playlists": {
            "playlist": playlists,
        },
    }


async def handle_get_playlist(call: SubsonicCall) -> dict[str, Any]:
    # The entries in playlist order; a private playlist of another user is not found
    user = call.get_user()
    playlist_id = parse_id_of_kind(call.get_required_param("id"), PLAYLIST_KIND)
    playlist = await load_playlist(call.session, playlist_id)
    if playlist.user_id != user.id and not playlist.public:
        raise SubsonicError(ERROR_NOT_FOUND, f"Playlist {playlist_id} not found")
    songs = await list_playlist_songs(call.session, playlist.id)
    owner_names = await read_owner_names(call.session, [playlist])
    owner_name = owner_names[playlist.user_id]
    values = get_playlist_resource(playlist, owner_name, len(songs))
    values["duration"] = sum_song_durations(songs)
    values["entry"] = []
    for song in songs:
        values["entry"].append(get_song_resource(song))
    return {"playlist": values}


async def read_owner_names(session: AsyncSession, playlists: list[Playlist]) -> dict[int, str]:
    # The name of the user of each playlist, by user id
    user_ids: list[int] = []
    for playlist in playlists:
        if playlist.user_id not in user_ids:
            user_ids.append(playlist.user_id)
    user_service = UserService(session)
    users = await user_service.find_by_ids(user_ids)
    names_by_id: dict[int, str] = {}
    for user in users:
        names_by_id[user.id] = user.name
    return names_by_id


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
