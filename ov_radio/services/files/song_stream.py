import io
import zipfile
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from ov_radio.models.song import Song
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PathBuilder

SONG_MEDIA_TYPE = "audio/ogg"
ZIP_MEDIA_TYPE = "application/zip"

# Name of the zip of several songs
ZIP_NAME = "OV-Radio.zip"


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

def build_download_entries(songs: list[Song]) -> list[DownloadEntry]:
    # The songs as files to download, each with the name of its artist and title; two with the same name, which a zip
    # cannot hold, get " (2)", " (3)"... The songs need their file, their size and their artist_songs
    entries = []
    taken_names = set()
    for song in songs:
        ref = read_song_ref(song)
        extension = PurePosixPath(ref).suffix.lower()
        name = PathBuilder.download_name(song, extension)
        copy = 1
        while name.lower() in taken_names:
            copy = copy + 1
            name = PathBuilder.download_name(song, f" ({copy}){extension}")
        taken_names.add(name.lower())
        entries.append(DownloadEntry(ref=ref, size=read_song_size(song), name=name))
    return entries


def build_content_disposition(file_name: str) -> str:
    # The browser saves the answer with that name; one that is not plain ASCII goes encoded, as RFC 6266 says
    quoted = quote(file_name)
    if quoted == file_name:
        return f'attachment; filename="{file_name}"'
    return f"attachment; filename*=utf-8''{quoted}"


async def build_download_response(file_service: FileService, entries: list[DownloadEntry], request: Request) -> Response:
    # One song goes as its file, with ranges so the browser can resume it; more go in one zip, sent while it is written
    if len(entries) == 1:
        entry = entries[0]
        response = await build_stream_response(file_service, entry.ref, entry.size, request, SONG_MEDIA_TYPE)
        response.headers["Content-Disposition"] = build_content_disposition(entry.name)
        return response
    headers = {
        "Content-Disposition": build_content_disposition(ZIP_NAME),
    }
    return StreamingResponse(stream_zip(file_service, entries), media_type=ZIP_MEDIA_TYPE, headers=headers)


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


async def stream_zip(file_service: FileService, entries: list[DownloadEntry]) -> AsyncIterator[bytes]:
    # Stored, not compressed: the audio already is. Every file is read in chunks and goes out as it is read, so the zip is
    # never whole in memory or on disk
    sink = ZipSink()
    date_time = datetime.now().timetuple()[:6]
    with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_STORED) as archive:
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
    # The directory of the zip, written when it closes
    yield sink.take()

# endregion
