import asyncio
import time
from typing import Any

import httpx

from .deezer_error import DeezerError

BASE_URL = "https://api.deezer.com"

# Seconds between two calls to Deezer
CALL_INTERVAL_SECONDS = 0.5

# Tracks of a search, at most
SEARCH_LIMIT = 25


def clean_phrase(text: str) -> str:
    # A quote would end the phrase of the query
    return text.replace('"', " ")


class DeezerClient:
    # The public API of Deezer, JSON answers, no key. The calls go one at a time and wait for the interval

    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self.http_client = http_client
        self.lock = asyncio.Lock()
        self.last_call_at = 0.0

    async def close(self) -> None:
        await self.http_client.aclose()

    async def search_tracks(self, artist: str, title: str) -> list[dict[str, Any]]:
        query = 'artist:"' + clean_phrase(artist) + '" track:"' + clean_phrase(title) + '"'
        params = {
            "q": query,
            "limit": SEARCH_LIMIT,
        }
        answer = await self.request_json("/search", params)
        return answer["data"]

    async def list_radio_tracks(self, artist_id: int, limit: int) -> list[dict[str, Any]]:
        answer = await self.request_json(f"/artist/{artist_id}/radio", {"limit": limit})
        return answer["data"]

    async def request_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        async with self.lock:
            pause = self.last_call_at + CALL_INTERVAL_SECONDS - time.monotonic()
            if pause > 0:
                await asyncio.sleep(pause)
            try:
                response = await self.http_client.get(BASE_URL + path, params=params)
            finally:
                self.last_call_at = time.monotonic()
        response.raise_for_status()
        answer = response.json()
        if "error" in answer:
            raise DeezerError(answer["error"]["message"], answer["error"].get("code"))
        return answer
