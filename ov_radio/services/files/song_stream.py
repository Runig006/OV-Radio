import io
import secrets
import time
import zipfile
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from ov_radio.database.sessions import session_factory
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import Song
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PathBuilder

SONG_MEDIA_TYPE = "audio/ogg"
ZIP_MEDIA_TYPE = "application/zip"

# Name of the zip of several songs
ZIP_NAME = "OV-Radio.zip"

# How long a download ticket lasts, in seconds; the ticket can be used again until then
DOWNLOAD_TICKET_SECONDS = 120

# Songs a download reads, and names, at a time
DOWNLOAD_BATCH_SIZE = 500

# The downloads prepared: ticket -> {user_id, filter, expires_at}. The filter says which songs, they are read when the
# download goes. It lives in the memory of the process, and OV-Radio runs one uvicorn process: a restart forgets them
download_tickets: dict[str, dict[str, Any]] = {}


@dataclass
class DownloadEntry:
    # A song file the user downloads: where it is, how big, and the name it gets
    ref: str
    size: int
    name: str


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


# region Downloads

def create_download_ticket(user_id: int, list_filter: dict[str, Any]) -> str:
    # The ticket of a download of the songs the filter matches. The tickets past their time go now, so no timer is needed
    now = time.monotonic()
    expired_tickets = []
    for ticket, download in download_tickets.items():
        if download["expires_at"] <= now:
            expired_tickets.append(ticket)
    for ticket in expired_tickets:
        del download_tickets[ticket]
    new_ticket = secrets.token_urlsafe()
    download_tickets[new_ticket] = {
        "user_id": user_id,
        "filter": list_filter,
        "expires_at": now + DOWNLOAD_TICKET_SECONDS,
    }
    return new_ticket


def find_download_filter(ticket: str, user_id: int) -> dict[str, Any]:
    # The filter of the ticket of that user. A ticket that does not exist, that has expired or that is of another user
    # answers the same, so nobody learns which tickets exist
    download = download_tickets.get(ticket)
    if download is None or download["user_id"] != user_id or download["expires_at"] <= time.monotonic():
        raise NotFoundError("The download does not exist or has expired")
    return download["filter"]


def build_single_download_entry(song: Song) -> DownloadEntry:
    # One song as its file, named "<artist> - <title>". The song needs its file, its size and its artist_songs
    ref = read_song_ref(song)
    extension = PurePosixPath(ref).suffix.lower()
    name = PathBuilder.download_name(song, extension)
    return DownloadEntry(ref=ref, size=read_song_size(song), name=name)


def build_zip_download_entries(songs: list[Song], taken_names: set[str]) -> list[DownloadEntry]:
    # The songs as files of a zip, each in the folders of the catalog without the ids and without the music and files
    # folders. taken_names are the names the zip has already, in lower case, and get the ones of these songs: two with
    # the same name, which a zip cannot hold, get " (2)", " (3)"... The songs need their file, their size, their
    # artist_songs and their album_songs
    entries = []
    for song in songs:
        ref = read_song_ref(song)
        extension = PurePosixPath(ref).suffix.lower()
        folder = PathBuilder.song_dir(song, False)
        name = f"{folder}/{PathBuilder.song_file_name(song, extension, False)}"
        copy = 1
        while name.lower() in taken_names:
            copy = copy + 1
            name = f"{folder}/{PathBuilder.song_file_name(song, f' ({copy}){extension}', False)}"
        taken_names.add(name.lower())
        entries.append(DownloadEntry(ref=ref, size=read_song_size(song), name=name))
    return entries


def build_content_disposition(file_name: str) -> str:
    # The browser saves the answer with that name; one that is not plain ASCII goes encoded, as RFC 6266 says
    quoted = quote(file_name)
    if quoted == file_name:
        return f'attachment; filename="{file_name}"'
    return f"attachment; filename*=utf-8''{quoted}"


async def build_single_download_response(file_service: FileService, song: Song, request: Request) -> Response:
    # One song goes as its file, with ranges so the browser can resume it
    entry = build_single_download_entry(song)
    response = await build_stream_response(file_service, entry.ref, entry.size, request, SONG_MEDIA_TYPE)
    response.headers["Content-Disposition"] = build_content_disposition(entry.name)
    return response


def build_zip_download_response(file_service: FileService, list_filter: dict[str, Any]) -> Response:
    # The songs of the filter go in one zip, sent while it is written
    headers = {
        "Content-Disposition": build_content_disposition(ZIP_NAME),
    }
    return StreamingResponse(stream_zip(file_service, list_filter), media_type=ZIP_MEDIA_TYPE, headers=headers)


class ZipSink(io.RawIOBase):
    # Where zipfile writes the archive: the bytes wait here until the stream takes them. It cannot seek, so zipfile writes
    # the checksum and the size of each file after the file, and nothing written has to be written again

    def __init__(self) -> None:
        super().__init__()
        self.buffer = bytearray()
        self.position = 0

    def writable(self) -> bool:
        return True

    def write(self, data: bytes) -> int:
        self.buffer.extend(data)
        self.position = self.position + len(data)
        return len(data)

    def tell(self) -> int:
        return self.position

    def take(self) -> bytes:
        data = bytes(self.buffer)
        self.buffer.clear()
        return data


async def stream_zip(file_service: FileService, list_filter: dict[str, Any]) -> AsyncIterator[bytes]:
    # Stored, not compressed: the audio already is. Every file is read in chunks and goes out as it is read, so the zip is
    # never whole in memory or on disk. The songs of the filter are read DOWNLOAD_BATCH_SIZE at a time, each batch in a
    # session of its own that closes before its files are read: neither the list nor a connection waits for the zip
    sink = ZipSink()
    date_time = datetime.now().timetuple()[:6]
    taken_names = set()
    cursor = None
    with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_STORED) as archive:
        while True:
            page = {
                "cursor": cursor,
                "limit": DOWNLOAD_BATCH_SIZE,
            }
            async with session_factory() as session:
                batch = await SongService(session).list_models(list_filter, page)
                entries = build_zip_download_entries(batch["items"], taken_names)
            cursor = batch["next_cursor"]
            for entry in entries:
                name, key = file_service.split_ref(entry.ref)
                backend = file_service.backend(name)
                info = zipfile.ZipInfo(entry.name, date_time=date_time)
                info.file_size = entry.size
                with archive.open(info, mode="w") as target:
                    async with aclosing(backend.read_range(key, 0, None)) as chunks:
                        async for chunk in chunks:
                            target.write(chunk)
                            yield sink.take()
                yield sink.take()
            if cursor is None:
                break
    # The directory of the zip, written when it closes
    yield sink.take()

# endregion
