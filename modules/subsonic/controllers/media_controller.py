from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import Song
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.song_stream import SONG_MEDIA_TYPE, build_stream_response, read_song_ref, read_song_size

from ..protocol.subsonic_call import SubsonicCall
from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import ALBUM_KIND, ARTIST_KIND, PLAYLIST_KIND, SONG_KIND, SubsonicId, parse_subsonic_id
from ..resources.subsonic_resource import (
    load_album,
    load_artist,
    load_playlist,
    load_visible_song,
    load_visible_song_by_text,
)
from .playlist_controller import is_shared_with

COVER_MEDIA_TYPE = "image/webp"


async def handle_stream(call: SubsonicCall) -> Response:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return await build_song_file_response(call, song)


async def handle_download(call: SubsonicCall) -> Response:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return await build_song_file_response(call, song)


async def handle_get_cover_art(call: SubsonicCall) -> Response:
    cover_id = parse_subsonic_id(call.get_required_param("id"))
    ref = await find_cover_ref(call.session, cover_id, call.get_user().id)
    file_service = get_file_service()
    await call.session.commit()
    content = await file_service.read_bytes(ref)
    return Response(content=content, media_type=COVER_MEDIA_TYPE)


async def build_song_file_response(call: SubsonicCall, song: Song) -> Response:
    # The file is streamed by the backend, with ranges, whatever the storage
    file_service = get_file_service()
    ref = read_song_ref(song)
    size = read_song_size(song)
    await call.session.commit()
    return await build_stream_response(file_service, ref, size, call.request, SONG_MEDIA_TYPE)


async def find_cover_ref(session: AsyncSession, cover_id: SubsonicId, user_id: int) -> str:
    # The cover of a song is its own, else the one of its primary album; albums, artists and playlists have their own. A
    # private playlist not shared with the user is not found
    if cover_id.kind == SONG_KIND:
        return await find_song_cover_ref(session, cover_id.number)
    if cover_id.kind == ALBUM_KIND:
        album = await load_album(session, cover_id.number)
        return require_cover_ref(album.cover, "album", cover_id.number)
    if cover_id.kind == ARTIST_KIND:
        artist = await load_artist(session, cover_id.number)
        return require_cover_ref(artist.image, "artist", cover_id.number)
    if cover_id.kind == PLAYLIST_KIND:
        playlist = await load_playlist(session, cover_id.number)
        if not playlist.public and not is_shared_with(playlist, user_id):
            raise SubsonicError(ERROR_NOT_FOUND, f"Playlist {cover_id.number} not found")
        return require_cover_ref(playlist.cover, "playlist", cover_id.number)
    raise SubsonicError(ERROR_NOT_FOUND, f"No cover art for {cover_id.kind}-{cover_id.number}")


async def find_song_cover_ref(session: AsyncSession, song_id: int) -> str:
    song = await load_visible_song(session, song_id)
    return require_cover_ref(song.get_cover_ref(), "song", song_id)


def require_cover_ref(ref: str | None, label: str, number: int) -> str:
    if ref is None:
        raise SubsonicError(ERROR_NOT_FOUND, f"No cover art for {label} {number}")
    return ref
