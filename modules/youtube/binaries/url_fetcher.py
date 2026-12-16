from pathlib import Path

import httpx

# Seconds without a byte before a download gives up
FETCH_TIMEOUT_SECONDS = 60.0


class UrlFetcher:
    # Downloads a URL into a file, following the redirects of the GitHub releases

    async def fetch(self, url: str, target: Path) -> None:
        async with httpx.AsyncClient(follow_redirects=True, timeout=FETCH_TIMEOUT_SECONDS) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                with target.open("wb") as target_file:
                    async for chunk in response.aiter_bytes():
                        target_file.write(chunk)
