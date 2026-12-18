from pathlib import Path

from .image_downloader import ImageDownloader

# The front cover of a release group, 500 pixels wide; the site redirects to the file
COVER_URL = "https://coverartarchive.org/release-group/{album_id}/front-500"


class CoverArtClient:
    # Covers of the albums, by MusicBrainz release group id; a missing cover is an answer, not an error

    def __init__(self, downloader: ImageDownloader) -> None:
        self.downloader = downloader

    async def download_cover(self, album_id: str, target: Path) -> bool:
        url = COVER_URL.format(album_id=album_id)
        return await self.downloader.download_image(url, target)
