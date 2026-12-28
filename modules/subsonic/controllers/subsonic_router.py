from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import get_session
from ov_radio.modules.access.module_key_access import ModuleKeyAccess

from ..protocol.subsonic_auth import authenticate_subsonic_call
from ..protocol.subsonic_call import DEFAULT_RESPONSE_FORMAT, SubsonicCall, pick_response_format, read_request_params
from ..protocol.subsonic_error import ERROR_GENERIC, SubsonicError
from ..protocol.subsonic_response import render_failed_response, render_ok_response
from .browsing_controller import (
    handle_get_album,
    handle_get_album_info2,
    handle_get_artist,
    handle_get_artist_info2,
    handle_get_artists,
    handle_get_lyrics,
    handle_get_song,
)
from .list_controller import (
    handle_get_album_list2,
    handle_get_genres,
    handle_get_random_songs,
    handle_get_similar_songs,
    handle_get_songs_by_genre,
    handle_get_top_songs,
    handle_search2,
    handle_search3,
)
from .media_controller import handle_download, handle_get_cover_art, handle_stream
from .playlist_controller import handle_get_playlist, handle_get_playlists
from .system_controller import (
    handle_get_license,
    handle_get_music_folders,
    handle_get_open_subsonic_extensions,
    handle_ping,
)

VIEW_SUFFIX = ".view"
NOT_IMPLEMENTED_PREFIX = "Not implemented yet: "

SubsonicHandler = Callable[[SubsonicCall], Awaitable[dict[str, Any] | Response]]

SUBSONIC_HANDLERS: dict[str, SubsonicHandler] = {
    "ping": handle_ping,
    "getLicense": handle_get_license,
    "getOpenSubsonicExtensions": handle_get_open_subsonic_extensions,
    "getMusicFolders": handle_get_music_folders,
    "getArtists": handle_get_artists,
    "getArtist": handle_get_artist,
    "getAlbum": handle_get_album,
    "getSong": handle_get_song,
    "getArtistInfo2": handle_get_artist_info2,
    "getAlbumInfo2": handle_get_album_info2,
    "getLyrics": handle_get_lyrics,
    "getTopSongs": handle_get_top_songs,
    "getSimilarSongs": handle_get_similar_songs,
    "getAlbumList2": handle_get_album_list2,
    "getRandomSongs": handle_get_random_songs,
    "getSongsByGenre": handle_get_songs_by_genre,
    "getGenres": handle_get_genres,
    "search2": handle_search2,
    "search3": handle_search3,
    "getPlaylists": handle_get_playlists,
    "getPlaylist": handle_get_playlist,
    "stream": handle_stream,
    "download": handle_download,
    "getCoverArt": handle_get_cover_art,
}

# The endpoints that answer before any login: clients ask them to learn what the server offers
NO_AUTH_ENDPOINT_NAMES: tuple[str, ...] = ("getOpenSubsonicExtensions",)


def find_endpoint_handler(endpoint_name: str) -> SubsonicHandler:
    if endpoint_name not in SUBSONIC_HANDLERS:
        raise SubsonicError(ERROR_GENERIC, f"{NOT_IMPLEMENTED_PREFIX}{endpoint_name}")
    return SUBSONIC_HANDLERS[endpoint_name]


class SubsonicRouter:
    # The one router of the Subsonic API, /rest/<endpoint> for GET and POST; api_keys is the key access the core bound
    # to this module
    def __init__(self, api_keys: ModuleKeyAccess) -> None:
        self.api_keys = api_keys

    def build_router(self) -> APIRouter:
        router = APIRouter()
        router.add_api_route("/rest/{endpoint}", self.handle_request, methods=["GET", "POST"], name="subsonic",
                             include_in_schema=False)
        return router

    async def handle_request(
        self,
        endpoint: str,
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> Response:
        # Failures come back as the failed envelope, in the format the call asked for (xml when it is not known)
        format_name = DEFAULT_RESPONSE_FORMAT
        try:
            endpoint_name = endpoint.removesuffix(VIEW_SUFFIX)
            params = await read_request_params(request)
            format_name = pick_response_format(params)
            handler = find_endpoint_handler(endpoint_name)
            call = SubsonicCall(params=params, session=session, request=request, user=None)
            if endpoint_name not in NO_AUTH_ENDPOINT_NAMES:
                call.user = await authenticate_subsonic_call(call, self.api_keys)
            result = await handler(call)
        except SubsonicError as error:
            return render_failed_response(format_name, error)
        if isinstance(result, Response):
            return result
        return render_ok_response(format_name, result)
