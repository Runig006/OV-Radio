from fastapi import Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import Song
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.file_service import FileService

from ..protocol.subsonic_call import SubsonicCall
from ..protocol.subsonic_error import ERROR_NOT_FOUND, SubsonicError
from ..protocol.subsonic_id import ALBUM_KIND, ARTIST_KIND, SONG_KIND, SubsonicId, parse_subsonic_id
from ..resources.subsonic_resource import load_album, load_artist, load_visible_song, load_visible_song_by_text

SONG_MEDIA_TYPE = "audio/ogg"
COVER_MEDIA_TYPE = "image/webp"


async def handle_stream(call: SubsonicCall) -> Response:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return await build_song_file_response(call, song)


async def handle_download(call: SubsonicCall) -> Response:
    song = await load_visible_song_by_text(call.session, call.get_required_param("id"))
    return await build_song_file_response(call, song)


async def handle_get_cover_art(call: SubsonicCall) -> Response:
    cover_id = parse_subsonic_id(call.get_required_param("id"))
    ref = await find_cover_ref(call.session, cover_id)
    file_service = get_file_service()
    await call.session.commit()
    content = await file_service.read_bytes(ref)
    return Response(content=content, media_type=COVER_MEDIA_TYPE)


async def build_song_file_response(call: SubsonicCall, song: Song) -> Response:
    # A storage that gives a download URL is redirected to; the others are streamed, with ranges
    file_service = get_file_service()
    ref = read_song_ref(song)
    name, key = file_service.split_ref(ref)
    backend = file_service.backend(name)
    download_url = await backend.download_url(key)
    await call.session.commit()
    if download_url is not None:
        return RedirectResponse(url=download_url)
    return await build_stream_response(file_service, ref, read_song_size(song), call.request, SONG_MEDIA_TYPE)


async def build_stream_response(
    file_service: FileService,
    ref: str,
    size: int,
    request: Request,
    media_type: str,
) -> Response:
    name, key = file_service.split_ref(ref)
    backend = file_service.backend(name)
    range_bounds = parse_range_header(request.headers.get("range"), size)
    if range_bounds is None:
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(size),
        }
        return StreamingResponse(backend.read_range(key, 0, None), media_type=media_type, headers=headers)
    start, end = range_bounds
    if start > end:
        unsatisfied_headers = {
            "Content-Range": f"bytes */{size}",
        }
        return Response(status_code=416, headers=unsatisfied_headers)
    partial_headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Content-Range": f"bytes {start}-{end}/{size}",
    }
    return StreamingResponse(
        backend.read_range(key, start, end),
        status_code=206,
        media_type=media_type,
        headers=partial_headers,
    )


def parse_range_header(header_value: str | None, size: int) -> tuple[int, int] | None:
    # The one byte range of a Range header as (start, end), both inclusive, clipped to the size. None when there is
    # no range or it is not a single bytes range: RFC 7233 lets a server ignore those and send the whole file
    if header_value is None:
        return None
    unit, _, spec = header_value.partition("=")
    if unit.strip() != "bytes" or "," in spec:
        return None
    start_text, _, end_text = spec.partition("-")
    try:
        if start_text == "":
            suffix_length = int(end_text)
            return max(size - suffix_length, 0), size - 1
        start = int(start_text)
        end = size - 1 if end_text == "" else int(end_text)
    except ValueError:
        return None
    return start, min(end, size - 1)


def read_song_ref(song: Song) -> str:
    # A song that is placed has its file
    if song.file is None:
        raise ValueError(f"Song {song.id} is placed but has no file")
    return song.file


def read_song_size(song: Song) -> int:
    # Placing a song sets its size, which the ranges need
    if song.size is None:
        raise ValueError(f"Song {song.id} is placed but has no size")
    return song.size


async def find_cover_ref(session: AsyncSession, cover_id: SubsonicId) -> str:
    # The cover of a song is its own, else the one of its primary album; albums and artists have their own
    if cover_id.kind == SONG_KIND:
        return await find_song_cover_ref(session, cover_id.number)
    if cover_id.kind == ALBUM_KIND:
        album = await load_album(session, cover_id.number)
        return require_cover_ref(album.cover, "album", cover_id.number)
    if cover_id.kind == ARTIST_KIND:
        artist = await load_artist(session, cover_id.number)
        return require_cover_ref(artist.image, "artist", cover_id.number)
    raise SubsonicError(ERROR_NOT_FOUND, f"No cover art for {cover_id.kind}-{cover_id.number}")


async def find_song_cover_ref(session: AsyncSession, song_id: int) -> str:
    song = await load_visible_song(session, song_id)
    if song.cover is not None:
        return song.cover
    album_song = song.get_primary_album_song()
    if album_song is None:
        raise SubsonicError(ERROR_NOT_FOUND, f"No cover art for song {song_id}")
    return require_cover_ref(album_song.album.cover, "song", song_id)


def require_cover_ref(ref: str | None, label: str, number: int) -> str:
    if ref is None:
        raise SubsonicError(ERROR_NOT_FOUND, f"No cover art for {label} {number}")
    return ref
