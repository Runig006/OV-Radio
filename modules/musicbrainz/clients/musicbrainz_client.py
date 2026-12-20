import asyncio
from typing import Any

import httpx

from .musicbrainz_down_error import MusicbrainzDownError
from .musicbrainz_error import MusicbrainzError
from .request_pacer import RequestPacer

BASE_URL = "https://musicbrainz.org/ws/2"
NO_CONTACT_TEXT = "The contact setting is empty: MusicBrainz asks for a website or an e-mail"

# Answers that say "try again later"
RETRY_STATUSES = (503, 429)
MAX_ATTEMPTS = 7
# Waits between the attempts, when MusicBrainz does not say how long; a longer Retry-After of the answer wins
RETRY_DELAYS = (1, 2, 4, 8, 15, 30)
MAX_RETRY_AFTER_SECONDS = 30

SEARCH_LIMIT = "50"
# Without an artist the title alone finds more recordings, the matcher still checks the artists
SEARCH_LIMIT_TITLE_ONLY = "100"
RECORDING_INCLUDES = "artist-credits releases release-groups media isrcs genres url-rels"


def escape_phrase(text: str) -> str:
    # Inside a quoted phrase of the Lucene query, only \ and " need a backslash
    return text.replace("\\", "\\\\").replace('"', '\\"')


def join_phrases(texts: list[str]) -> str:
    # Each text as its own quoted phrase: "A" OR "B"
    phrases: list[str] = []
    for text in texts:
        phrases.append('"' + escape_phrase(text) + '"')
    return " OR ".join(phrases)


def build_http_client(version: str, contact: str) -> httpx.AsyncClient:
    # MusicBrainz asks every program to say who it is and how to reach whoever runs it
    headers = {
        "User-Agent": f"OV-Radio/{version} ( {contact} )",
    }
    return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)


def clean_isrc(isrc: str) -> str:
    cleaned = ""
    for character in isrc.upper():
        if character.isascii() and character.isalnum():
            cleaned += character
    return cleaned


class MusicbrainzClient:
    # The web service of MusicBrainz, JSON answers; every request waits its turn first

    def __init__(self, http_client: httpx.AsyncClient, pacer: RequestPacer) -> None:
        self.http_client = http_client
        self.pacer = pacer

    async def search_recordings(self, title: str, artists: list[str], album: str | None = None) -> list[dict[str, Any]]:
        query = 'recording:"' + escape_phrase(title) + '"'
        limit = SEARCH_LIMIT_TITLE_ONLY
        if artists:
            query = query + " AND artist:(" + join_phrases(artists) + ")"
            limit = SEARCH_LIMIT
        if album is not None:
            query = query + ' AND release:"' + escape_phrase(album) + '"'
        answer = await self.request_json("/recording", {"query": query, "fmt": "json", "limit": limit})
        return answer["recordings"]

    async def search_recordings_by_isrc(self, isrc: str) -> list[dict[str, Any]]:
        query = "isrc:" + clean_isrc(isrc)
        answer = await self.request_json("/recording", {"query": query, "fmt": "json", "limit": SEARCH_LIMIT})
        return answer["recordings"]

    async def read_recording(self, recording_id: str) -> dict[str, Any]:
        return await self.request_json(
            "/recording/" + recording_id,
            {"fmt": "json", "inc": RECORDING_INCLUDES},
        )

    async def request_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        url = BASE_URL + path
        for attempt in range(MAX_ATTEMPTS):
            await self.pacer.wait_turn()
            retry_after = None
            try:
                response = await self.http_client.get(url, params=params)
            except httpx.TransportError as error:
                problem = repr(error)
            else:
                if response.status_code == 200:
                    return response.json()
                if response.status_code not in RETRY_STATUSES:
                    raise MusicbrainzError("MusicBrainz answered with status " + str(response.status_code))
                problem = "status " + str(response.status_code)
                retry_after = response.headers.get("Retry-After")
            if attempt < MAX_ATTEMPTS - 1:
                delay = RETRY_DELAYS[attempt]
                if retry_after is not None and retry_after.isdecimal():
                    delay = max(delay, min(int(retry_after), MAX_RETRY_AFTER_SECONDS))
                await asyncio.sleep(delay)
        raise MusicbrainzDownError("MusicBrainz does not answer: " + problem)
