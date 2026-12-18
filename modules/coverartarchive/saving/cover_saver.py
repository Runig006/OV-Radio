import asyncio
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import av
import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album import Album
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.image_saver import ImageSaver

from ..clients.cover_art_client import CoverArtClient
from ..clients.image_downloader import ImageDownloader
from ..missing_covers import MissingCovers

MUSICBRAINZ_PROVIDER = "musicbrainz.org"
PICTURE_SUFFIX = ".image"
# Answers of a site that is down: asking for the next picture is pointless
SITE_DOWN_STATUSES = (429, 503)


class CoverSaver:
    # Covers of the albums that have none, from the MusicBrainz id of the album. A cover is saved as soon as it is
    # downloaded; a site that fails is asked again in a later pack, only for what is still missing
    def __init__(self, version: str, work_dir: Path) -> None:
        self.version = version
        self.work_dir = work_dir

    # region Songs

    async def save_song_covers(self, song_ids: list[int], session: AsyncSession) -> dict[int, str]:
        missing = await self.find_missing_covers(song_ids, session)
        if not missing.album_mbids:
            return {}
        # No transaction stays open while the internet answers; what is needed is plain values by now
        await session.commit()

        async with self.build_http_client() as http_client:
            error_by_album_id = await self.save_covers(missing.album_mbids, session, http_client)
        error_by_song_id: dict[int, str] = {}
        self.add_song_errors(error_by_song_id, error_by_album_id, missing.song_ids_by_album_id)
        return error_by_song_id

    async def find_missing_covers(self, song_ids: list[int], session: AsyncSession) -> MissingCovers:
        # The albums of the songs that have no cover yet, each with its MusicBrainz id by album id, and the songs that
        # have them
        missing = MissingCovers()
        songs = await SongService(session).find_meta_songs(song_ids)
        album_ids: list[int] = []
        for song in songs:
            for album_song in song.album_songs:
                self.add_unique_id(album_ids, album_song.album_id)
                self.add_song_id(missing.song_ids_by_album_id, album_song.album_id, song.id)

        albums = await AlbumService(session).find_by_ids(album_ids)
        for album in albums:
            if album.cover is not None:
                continue
            mbid = self.find_musicbrainz_id(album)
            if mbid is not None:
                missing.album_mbids[album.id] = mbid
        return missing

    def add_unique_id(self, ids: list[int], row_id: int) -> None:
        if row_id not in ids:
            ids.append(row_id)

    def add_song_id(self, song_ids_by_row_id: dict[int, list[int]], row_id: int, song_id: int) -> None:
        if row_id not in song_ids_by_row_id:
            song_ids_by_row_id[row_id] = []
        self.add_unique_id(song_ids_by_row_id[row_id], song_id)

    def find_musicbrainz_id(self, album: Album) -> str | None:
        # The release group id, read back from the stored id of the album
        musicbrainz = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        for external_id in album.external_ids:
            if external_id.provider == MUSICBRAINZ_PROVIDER:
                return musicbrainz.split_external_id(external_id.external_id)["id"]
        return None

    def add_song_errors(
        self,
        error_by_song_id: dict[int, str],
        error_by_row_id: dict[int, str],
        song_ids_by_row_id: dict[int, list[int]],
    ) -> None:
        # A song keeps the first error of its albums
        for row_id in error_by_row_id:
            for song_id in song_ids_by_row_id[row_id]:
                if song_id not in error_by_song_id:
                    error_by_song_id[song_id] = error_by_row_id[row_id]

    # endregion

    # region Pictures

    async def save_covers(
        self,
        album_mbids: dict[int, str],
        session: AsyncSession,
        http_client: httpx.AsyncClient,
    ) -> dict[int, str]:
        # The error text of each album whose cover failed, by album id
        client = CoverArtClient(ImageDownloader(http_client))
        saver = ImageSaver(session)
        service = AlbumService(session)
        return await self.save_pictures(album_mbids, saver, service, "cover", client.download_cover)

    async def save_pictures(
        self,
        key_by_row_id: dict[int, str],
        saver: ImageSaver,
        service: BasicCrudService,
        column: str,
        fetch: Callable[[str, Path], Awaitable[bool]],
    ) -> dict[int, str]:
        # A picture that fails does not stop the next ones; a site that is down stops the loop, and so fails the rest
        error_by_row_id: dict[int, str] = {}
        row_ids = list(key_by_row_id.keys())
        for position, row_id in enumerate(row_ids):
            try:
                await self.save_picture(saver, service, row_id, column, fetch, key_by_row_id[row_id])
            except httpx.HTTPError as error:
                log(LogSeverity.WARNING, f"The {column} of row {row_id} failed: {repr(error)}")
                if self.is_site_down(error):
                    for down_id in row_ids[position:]:
                        error_by_row_id[down_id] = repr(error)
                    break
                error_by_row_id[row_id] = repr(error)
        return error_by_row_id

    def is_site_down(self, error: httpx.HTTPError) -> bool:
        if isinstance(error, httpx.TransportError):
            return True
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code in SITE_DOWN_STATUSES
        return False

    async def save_picture(
        self,
        saver: ImageSaver,
        service: BasicCrudService,
        row_id: int,
        column: str,
        fetch: Callable[[str, Path], Awaitable[bool]],
        key: str,
    ) -> None:
        # Downloads one picture and saves it at once; a file that is not a picture is logged and skipped
        path = await self.new_picture_path()
        try:
            found = await fetch(key, path)
            if not found:
                return
            await saver.save_image(service, row_id, column, path)
        except (ValueError, av.FFmpegError) as error:
            log(LogSeverity.WARNING, f"The picture {column} of row {row_id} is not usable: {error}")
        finally:
            await asyncio.to_thread(path.unlink, missing_ok=True)

    async def new_picture_path(self) -> Path:
        folder = self.work_dir
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        return folder / f"{uuid.uuid4().hex}{PICTURE_SUFFIX}"

    # endregion

    # region Client

    def build_http_client(self) -> httpx.AsyncClient:
        headers = {
            "User-Agent": f"OV-Radio/{self.version}",
        }
        return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)

    # endregion
