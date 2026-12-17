import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import av
import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.modules.module import Module
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService

from .clients.artist_photo_client import ArtistPhotoClient
from .clients.cover_art_client import CoverArtClient
from .clients.image_downloader import ImageDownloader
from .saving.image_saver import ImageSaver

NO_CONTACT_TEXT = "The contact setting is empty: Wikimedia asks for a website or an e-mail"
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
PICTURE_FOLDER = "images"
PICTURE_SUFFIX = ".image"
# Answers of a site that is down: asking for the next picture is pointless
SITE_DOWN_STATUSES = (429, 503)


@dataclass
class MissingPictures:
    # The albums and artists that lack a picture, with their MusicBrainz id, and the songs each one belongs to
    album_mbids: dict[int, str] = field(default_factory=dict)
    artist_mbids: dict[int, str] = field(default_factory=dict)
    song_ids_by_album_id: dict[int, list[int]] = field(default_factory=dict)
    song_ids_by_artist_id: dict[int, list[int]] = field(default_factory=dict)


class MusicbrainzImagesModule(Module):
    # Covers of the albums and photos of the artists, from the MusicBrainz id they have. A picture is saved as soon as
    # it is downloaded; a site that fails is asked again in a later pack, only for what is still missing
    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        headers = {
            "User-Agent": f"OV-Radio/{self.version} ( {contact} )",
        }
        return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)

    async def process_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        missing = await self.find_missing_pictures(song_ids, session)
        if not missing.album_mbids and not missing.artist_mbids:
            return {}
        # No transaction stays open while the internet answers; what is needed is plain values by now
        await session.commit()

        contact = settings["contact"]
        if self.is_blank(contact):
            raise RuntimeError(NO_CONTACT_TEXT)
        async with self.build_http_client(contact) as http_client:
            error_by_album_id = await self.save_covers(missing.album_mbids, session, http_client)
            error_by_artist_id = await self.save_photos(missing.artist_mbids, session, http_client)
        error_by_song_id: dict[int, str] = {}
        self.add_song_errors(error_by_song_id, error_by_album_id, missing.song_ids_by_album_id)
        self.add_song_errors(error_by_song_id, error_by_artist_id, missing.song_ids_by_artist_id)
        return error_by_song_id

    def is_blank(self, contact: str | None) -> bool:
        return contact is None or contact.strip() == ""

    def add_song_errors(
        self,
        error_by_song_id: dict[int, str],
        error_by_row_id: dict[int, str],
        song_ids_by_row_id: dict[int, list[int]],
    ) -> None:
        # A song keeps the first error of its albums and artists
        for row_id in error_by_row_id:
            for song_id in song_ids_by_row_id[row_id]:
                if song_id not in error_by_song_id:
                    error_by_song_id[song_id] = error_by_row_id[row_id]

    async def find_missing_pictures(self, song_ids: list[int], session: AsyncSession) -> MissingPictures:
        # The albums and artists of the songs that have no picture yet, each with its MusicBrainz id by row id, and the
        # songs that have them
        missing = MissingPictures()
        songs = await SongService(session).find_by_ids(song_ids)
        album_ids: list[int] = []
        artist_ids: list[int] = []
        for song in songs:
            if song.deleted_at is not None or song.block_meta:
                continue
            for album_song in song.album_songs:
                self.add_unique_id(album_ids, album_song.album_id)
                self.add_song_id(missing.song_ids_by_album_id, album_song.album_id, song.id)
            for artist_song in song.artist_songs:
                self.add_unique_id(artist_ids, artist_song.artist_id)
                self.add_song_id(missing.song_ids_by_artist_id, artist_song.artist_id, song.id)

        albums = await AlbumService(session).find_by_ids(album_ids)
        for album in albums:
            for album_artist in album.album_artists:
                self.add_unique_id(artist_ids, album_artist.artist_id)
                for song_id in missing.song_ids_by_album_id[album.id]:
                    self.add_song_id(missing.song_ids_by_artist_id, album_artist.artist_id, song_id)
            if album.cover is not None:
                continue
            mbid = self.find_musicbrainz_id(album)
            if mbid is not None:
                missing.album_mbids[album.id] = mbid

        artists = await ArtistService(session).find_by_ids(artist_ids)
        for artist in artists:
            if artist.image is not None:
                continue
            mbid = self.find_musicbrainz_id(artist)
            if mbid is not None:
                missing.artist_mbids[artist.id] = mbid
        return missing

    def add_unique_id(self, ids: list[int], row_id: int) -> None:
        if row_id not in ids:
            ids.append(row_id)

    def add_song_id(self, song_ids_by_row_id: dict[int, list[int]], row_id: int, song_id: int) -> None:
        if row_id not in song_ids_by_row_id:
            song_ids_by_row_id[row_id] = []
        self.add_unique_id(song_ids_by_row_id[row_id], song_id)

    def find_musicbrainz_id(self, row: Album | Artist) -> str | None:
        for external_id in row.external_ids:
            if external_id.provider == MUSICBRAINZ_PROVIDER:
                return external_id.external_id
        return None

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

    async def save_photos(
        self,
        artist_mbids: dict[int, str],
        session: AsyncSession,
        http_client: httpx.AsyncClient,
    ) -> dict[int, str]:
        # One query for all the artists, then one picture each; the error text of each artist whose photo failed, by
        # artist id
        downloader = ImageDownloader(http_client)
        photo_client = ArtistPhotoClient(http_client, downloader)
        saver = ImageSaver(session)
        service = ArtistService(session)
        try:
            urls = await photo_client.find_photo_urls(list(artist_mbids.values()))
        except httpx.HTTPError as error:
            log(LogSeverity.WARNING, f"The photos of the artists {list(artist_mbids)} failed to load: {repr(error)}")
            error_by_artist_id: dict[int, str] = {}
            for artist_id in artist_mbids:
                error_by_artist_id[artist_id] = repr(error)
            return error_by_artist_id
        url_by_artist_id: dict[int, str] = {}
        for artist_id in artist_mbids:
            url = urls.get(artist_mbids[artist_id])
            if url is not None:
                url_by_artist_id[artist_id] = url
        return await self.save_pictures(url_by_artist_id, saver, service, "image", photo_client.download_photo)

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
        folder = Path(get_settings().work_dir) / PICTURE_FOLDER
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        return folder / f"{uuid.uuid4().hex}{PICTURE_SUFFIX}"
