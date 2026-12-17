import asyncio
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .image_downloader import ImageDownloader

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
COMMONS_FILE_URL = "https://commons.wikimedia.org/wiki/Special:FilePath/"

# Answers that say "try again later"
RETRY_STATUSES = (429, 503)
MAX_ATTEMPTS = 6
# Wait when Wikidata does not say how long, and the longest wait taken from Retry-After
DEFAULT_RETRY_SECONDS = 3
MAX_RETRY_SECONDS = 30

# Wikidata properties that hold the MusicBrainz artist ids and the pictures
ARTIST_ID_PROPERTY = "P434"
PICTURE_PROPERTY = "P18"

# Longest list of ids sent in one request
BATCH_SIZE = 50

UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# Wikimedia Commons serves a scaled copy of the picture with this parameter
PHOTO_WIDTH = 500


def read_retry_seconds(response: httpx.Response) -> int:
    value = response.headers.get("Retry-After")
    if value is None or not value.isdecimal():
        return DEFAULT_RETRY_SECONDS
    seconds = int(value)
    if seconds < 1:
        seconds = 1
    if seconds > MAX_RETRY_SECONDS:
        seconds = MAX_RETRY_SECONDS
    return seconds


def split_batches(ids: list[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    for start in range(0, len(ids), BATCH_SIZE):
        batches.append(ids[start : start + BATCH_SIZE])
    return batches


def build_search_statement(artist_ids: list[str]) -> str:
    statements: list[str] = []
    for artist_id in artist_ids:
        statements.append(ARTIST_ID_PROPERTY + "=" + artist_id)
    return "haswbstatement:" + "|".join(statements)


def read_claims(entity: dict[str, Any], property_id: str) -> list[dict[str, Any]]:
    # The API gives [] instead of {} when there are no claims
    claims_by_property = entity.get("claims")
    if not claims_by_property:
        return []
    return claims_by_property.get(property_id, [])


def read_values(entity: dict[str, Any], property_id: str) -> list[Any]:
    # Deprecated claims and claims without a value do not count; preferred claims replace the normal ones
    usable_claims: list[dict[str, Any]] = []
    for claim in read_claims(entity, property_id):
        if claim["rank"] == "deprecated":
            continue
        if claim["mainsnak"]["snaktype"] != "value":
            continue
        usable_claims.append(claim)
    preferred_claims: list[dict[str, Any]] = []
    for claim in usable_claims:
        if claim["rank"] == "preferred":
            preferred_claims.append(claim)
    chosen_claims = usable_claims
    if preferred_claims:
        chosen_claims = preferred_claims
    values: list[Any] = []
    for claim in chosen_claims:
        values.append(claim["mainsnak"]["datavalue"]["value"])
    return values


def find_held_artist_ids(entity: dict[str, Any], asked_ids: list[str]) -> list[str]:
    held_ids: list[str] = []
    for value in read_values(entity, ARTIST_ID_PROPERTY):
        if value in asked_ids and value not in held_ids:
            held_ids.append(value)
    return held_ids


def read_first_picture(entity: dict[str, Any]) -> str | None:
    pictures = read_values(entity, PICTURE_PROPERTY)
    if not pictures:
        return None
    return pictures[0]


def build_photo_url(file_name: str) -> str:
    return COMMONS_FILE_URL + quote(file_name, safe="") + "?width=" + str(PHOTO_WIDTH)


class ArtistPhotoClient:
    # Photos of the artists through the Wikidata API: the item with the MusicBrainz artist id (P434) and its first picture (P18)

    def __init__(self, http_client: httpx.AsyncClient, downloader: ImageDownloader) -> None:
        self.http_client = http_client
        self.downloader = downloader

    async def find_photo_urls(self, artist_ids: list[str]) -> dict[str, str]:
        # The ids that are not MusicBrainz ids never reach the request
        valid_ids: list[str] = []
        for artist_id in artist_ids:
            if UUID_PATTERN.fullmatch(artist_id) is not None:
                valid_ids.append(artist_id)
        if not valid_ids:
            return {}

        item_ids = await self.search_item_ids(valid_ids)
        # The first picture found for an artist stays
        photo_urls: dict[str, str] = {}
        for batch in split_batches(item_ids):
            entities = await self.fetch_entities(batch)
            for entity in entities:
                self.add_photo_urls(photo_urls, entity, valid_ids)
        return photo_urls

    async def download_photo(self, url: str, target: Path) -> bool:
        return await self.downloader.download_image(url, target)

    async def search_item_ids(self, artist_ids: list[str]) -> list[str]:
        item_ids: list[str] = []
        for batch in split_batches(artist_ids):
            params: dict[str, str] = {
                "action": "query",
                "list": "search",
                "srnamespace": "0",
                "srlimit": str(BATCH_SIZE),
                "srprop": "",
                "srsearch": build_search_statement(batch),
            }
            data = await self.get_json(params)
            for result in data["query"]["search"]:
                item_ids.append(result["title"])
        return item_ids

    async def fetch_entities(self, item_ids: list[str]) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "action": "wbgetentities",
            "ids": "|".join(item_ids),
            "props": "claims",
        }
        data = await self.get_json(params)
        entities: list[dict[str, Any]] = []
        for entity in data["entities"].values():
            entities.append(entity)
        return entities

    def add_photo_urls(self, photo_urls: dict[str, str], entity: dict[str, Any], asked_ids: list[str]) -> None:
        held_ids = find_held_artist_ids(entity, asked_ids)
        if not held_ids:
            return
        file_name = read_first_picture(entity)
        if file_name is None:
            return
        url = build_photo_url(file_name)
        for artist_id in held_ids:
            if artist_id not in photo_urls:
                photo_urls[artist_id] = url

    async def get_json(self, params: dict[str, str]) -> Any:
        request_params: dict[str, str] = {}
        request_params.update(params)
        request_params["format"] = "json"
        request_params["formatversion"] = "2"
        for attempt in range(MAX_ATTEMPTS):
            response = await self.http_client.get(WIKIDATA_API_URL, params=request_params)
            if response.status_code not in RETRY_STATUSES:
                break
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(read_retry_seconds(response))
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            raise RuntimeError("Wikidata answered with an error: " + data["error"]["info"])
        return data
