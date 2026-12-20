from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from ov_radio.models.song import Song
from ov_radio.services.files.file_service import FileService

SONG_MEDIA_TYPE = "audio/ogg"


async def build_stream_response(
    file_service: FileService,
    ref: str,
    size: int,
    request: Request,
    media_type: str,
) -> Response:
    # The file always goes through the backend, read in chunks, with ranges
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
