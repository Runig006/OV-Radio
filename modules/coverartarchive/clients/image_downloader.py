import asyncio
from pathlib import Path

import httpx

# Bigger answers are not a picture of an album or an artist
MAX_IMAGE_BYTES = 20 * 1024 * 1024
PART_SUFFIX = ".part"


class ImageDownloader:
    # Streams a picture into a file; the part file becomes the target only when it is complete

    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self.http_client = http_client

    async def download_image(self, url: str, target: Path) -> bool:
        part = target.with_name(target.name + PART_SUFFIX)
        try:
            found = await self.write_part(url, part)
            if not found:
                return False
            await asyncio.to_thread(part.replace, target)
        except BaseException:
            await asyncio.to_thread(part.unlink, missing_ok=True)
            raise
        return True

    async def write_part(self, url: str, part: Path) -> bool:
        async with self.http_client.stream("GET", url) as response:
            if response.status_code == 404:
                return False
            response.raise_for_status()
            total = 0
            with part.open("wb") as file:
                async for chunk in response.aiter_bytes():
                    total = total + len(chunk)
                    if total > MAX_IMAGE_BYTES:
                        raise ValueError(f"The picture is bigger than {MAX_IMAGE_BYTES} bytes: {url}")
                    await asyncio.to_thread(file.write, chunk)
        return True
