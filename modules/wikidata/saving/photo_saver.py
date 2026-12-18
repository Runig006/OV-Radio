import asyncio
import uuid
from pathlib import Path

import av
import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.files.image_saver import ImageSaver

from ..clients.image_downloader import ImageDownloader

PICTURE_SUFFIX = ".image"
# Answers of a site that is down: asking for the next picture is pointless
SITE_DOWN_STATUSES = (429, 503)


class PhotoSaver:
    # Downloads the photos of the artists and saves each one at once in its artist; a site that is down stops the rest

    def __init__(self, session: AsyncSession, http_client: httpx.AsyncClient, work_dir: Path) -> None:
        self.session = session
        self.downloader = ImageDownloader(http_client)
        self.work_dir = work_dir

    async def save_photos(self, url_by_artist_id: dict[int, str]) -> dict[int, str]:
        # The error text of each artist whose photo failed, by artist id
        error_by_artist_id: dict[int, str] = {}
        artist_ids = list(url_by_artist_id.keys())
        saver = ImageSaver(self.session)
        service = ArtistService(self.session)
        for position, artist_id in enumerate(artist_ids):
            try:
                await self.save_photo(saver, service, artist_id, url_by_artist_id[artist_id])
            except httpx.HTTPError as error:
                log(LogSeverity.WARNING, f"The photo of artist {artist_id} failed: {repr(error)}")
                if self.is_site_down(error):
                    for down_id in artist_ids[position:]:
                        error_by_artist_id[down_id] = repr(error)
                    break
                error_by_artist_id[artist_id] = repr(error)
        return error_by_artist_id

    def is_site_down(self, error: httpx.HTTPError) -> bool:
        if isinstance(error, httpx.TransportError):
            return True
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code in SITE_DOWN_STATUSES
        return False

    async def save_photo(
        self,
        saver: ImageSaver,
        service: ArtistService,
        artist_id: int,
        url: str,
    ) -> None:
        # Downloads one photo and saves it at once; a file that is not a picture is logged and skipped
        path = await self.new_picture_path()
        try:
            found = await self.downloader.download_image(url, path)
            if not found:
                return
            await saver.save_image(service, artist_id, "image", path)
        except (ValueError, av.FFmpegError) as error:
            log(LogSeverity.WARNING, f"The photo of artist {artist_id} is not usable: {error}")
        finally:
            await asyncio.to_thread(path.unlink, missing_ok=True)

    async def new_picture_path(self) -> Path:
        await asyncio.to_thread(self.work_dir.mkdir, parents=True, exist_ok=True)
        return self.work_dir / f"{uuid.uuid4().hex}{PICTURE_SUFFIX}"
