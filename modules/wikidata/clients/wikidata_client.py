import asyncio
import re
from typing import Any
from urllib.parse import quote

import httpx

from ov_radio.modules.module_registry import get_module_registry

from .wikidata_entry import WikidataEntry

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"

# Answers that say "try again later"
RETRY_STATUSES = (429, 503)
MAX_ATTEMPTS = 6
# Wait when Wikidata does not say how long, and the longest wait taken from Retry-After
DEFAULT_RETRY_SECONDS = 3
MAX_RETRY_SECONDS = 30

# Wikidata properties that hold the MusicBrainz ids
ARTIST_ID_PROPERTY = "P434"
ALBUM_ID_PROPERTY = "P436"

# Wikidata properties that hold the links and genres
ARTIST_SPOTIFY_PROPERTY = "P1902"
ALBUM_SPOTIFY_PROPERTY = "P2205"
# The kind of the Spotify id in the key spotify.com, by property
ARTIST_SPOTIFY_KIND = "artist"
ALBUM_SPOTIFY_KIND = "album"
ARTIST_WEBSITE_PROPERTY = "P856"
GENRE_PROPERTY = "P136"
PICTURE_PROPERTY = "P18"

# Wikimedia Commons serves a scaled copy of the picture with this parameter
COMMONS_FILE_URL = "https://commons.wikimedia.org/wiki/Special:FilePath/"
PHOTO_WIDTH = 500

# Longest text kept from Wikidata
VALUE_MAX_LENGTH = 512

# Longest list of ids sent in one request
BATCH_SIZE = 50

# Wikipedia sites read from the items, the Spanish one first
SITE_FILTER = "eswiki|enwiki"
WIKIPEDIA_SITES = ("eswiki", "enwiki")

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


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


def filter_uuids(mbids: list[str]) -> list[str]:
    valid = []
    for mbid in mbids:
        if UUID_PATTERN.fullmatch(mbid):
            valid.append(mbid)
    return valid


def split_batches(ids: list[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    for start in range(0, len(ids), BATCH_SIZE):
        batches.append(ids[start : start + BATCH_SIZE])
    return batches


def build_search_statement(id_property: str, mbids: list[str]) -> str:
    statements: list[str] = []
    for mbid in mbids:
        statements.append(id_property + "=" + mbid)
    return "haswbstatement:" + "|".join(statements)


def read_claims(entity: dict[str, Any], property_id: str) -> list[dict[str, Any]]:
    # The API gives [] instead of {} when there are no claims
    claims_by_property = entity.get("claims")
    if not claims_by_property:
        return []
    return claims_by_property.get(property_id, [])


def read_values(entity: dict[str, Any], property_id: str) -> list[Any]:
    # Deprecated claims and claims without a value are left out; preferred claims replace the normal ones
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


def build_photo_url(file_name: str) -> str:
    return COMMONS_FILE_URL + quote(file_name, safe="") + "?width=" + str(PHOTO_WIDTH)


def read_photo_url(entity: dict[str, Any], picture_property: str | None) -> str | None:
    # Only the artists have a photo: the first picture of the item is the one kept
    if picture_property is None:
        return None
    pictures = read_values(entity, picture_property)
    if not pictures:
        return None
    return build_photo_url(pictures[0])


def read_genre_ids(entity: dict[str, Any]) -> list[str]:
    genre_ids: list[str] = []
    for value in read_values(entity, GENRE_PROPERTY):
        genre_ids.append(value["id"])
    return genre_ids


def find_held_mbids(entity: dict[str, Any], id_property: str, asked_mbids: list[str]) -> list[str]:
    held_mbids: list[str] = []
    for value in read_values(entity, id_property):
        if value in asked_mbids and value not in held_mbids:
            held_mbids.append(value)
    return held_mbids


def read_sitelink_url(entity: dict[str, Any], site: str) -> str | None:
    # The API gives [] instead of {} when there are no sitelinks
    sitelinks = entity.get("sitelinks")
    if not sitelinks:
        return None
    sitelink = sitelinks.get(site)
    if sitelink is None:
        return None
    return sitelink["url"]


def read_links(
    item_id: str,
    entity: dict[str, Any],
    spotify_property: str,
    spotify_kind: str,
    website_property: str | None,
) -> list[tuple[str, Any, dict[str, str]]]:
    # The ids are built with the keys of the modules: a value that matches none of them is left out
    registry = get_module_registry()
    links: list[tuple[str, Any, dict[str, str]]] = []
    wikidata = registry.find_external_key("wikidata.org")
    links.append(("wikidata.org", wikidata.build_external_id({"id": item_id}), {}))
    spotify = registry.find_external_key("spotify.com")
    for spotify_id in read_values(entity, spotify_property):
        values = {"kind": spotify_kind, "id": spotify_id}
        links.append(("spotify.com", spotify.build_external_id(values), {}))
    if website_property is not None:
        official_website = registry.find_external_key("official_website")
        for url in read_values(entity, website_property):
            official_website_id = official_website.parse_external_id(url)
            if official_website_id is not None:
                links.append(("official_website", official_website_id, {}))
    wikipedia = registry.find_external_key("wikipedia.org")
    for site in WIKIPEDIA_SITES:
        url = read_sitelink_url(entity, site)
        if url is None:
            continue
        wikipedia_id = wikipedia.parse_external_id(url)
        if wikipedia_id is not None:
            links.append(("wikipedia.org", wikipedia_id, {}))
    return links


def add_link(entry: WikidataEntry, provider: str, value: Any, extras: dict[str, str]) -> None:
    if len(value) > VALUE_MAX_LENGTH:
        return
    entry.add_external_id(provider, value, extras)


def read_english_label(labels: dict[str, dict[str, Any]], item_id: str) -> str | None:
    entity = labels.get(item_id, {})
    # The API gives [] instead of {} when there are no labels
    label_by_language = entity.get("labels")
    if not label_by_language:
        return None
    english = label_by_language.get("en")
    if english is None:
        return None
    name = english["value"]
    if len(name) > VALUE_MAX_LENGTH:
        return None
    return name


class WikidataClient:
    # Looks up the links and genres of MusicBrainz artists and albums in the Wikidata API

    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self.http_client = http_client

    async def find_entries(self, artist_ids: list[str], album_ids: list[str]) -> dict[str, WikidataEntry]:
        valid_artist_ids = filter_uuids(artist_ids)
        valid_album_ids = filter_uuids(album_ids)
        if not valid_artist_ids and not valid_album_ids:
            return {}
        entries: dict[str, WikidataEntry] = {}
        genre_ids_by_mbid: dict[str, list[str]] = {}
        await self.add_items(
            entries,
            genre_ids_by_mbid,
            valid_artist_ids,
            ARTIST_ID_PROPERTY,
            ARTIST_SPOTIFY_PROPERTY,
            ARTIST_SPOTIFY_KIND,
            ARTIST_WEBSITE_PROPERTY,
            PICTURE_PROPERTY,
        )
        await self.add_items(
            entries,
            genre_ids_by_mbid,
            valid_album_ids,
            ALBUM_ID_PROPERTY,
            ALBUM_SPOTIFY_PROPERTY,
            ALBUM_SPOTIFY_KIND,
            None,
            None,
        )
        await self.add_genres(entries, genre_ids_by_mbid)
        return entries

    async def add_items(
        self,
        entries: dict[str, WikidataEntry],
        genre_ids_by_mbid: dict[str, list[str]],
        asked_mbids: list[str],
        id_property: str,
        spotify_property: str,
        spotify_kind: str,
        website_property: str | None,
        picture_property: str | None,
    ) -> None:
        item_ids = await self.search_item_ids(id_property, asked_mbids)
        entities = await self.fetch_entities(item_ids, "claims|sitelinks/urls", {"sitefilter": SITE_FILTER})
        for item_id, entity in entities.items():
            held_mbids = find_held_mbids(entity, id_property, asked_mbids)
            if not held_mbids:
                continue
            links = read_links(item_id, entity, spotify_property, spotify_kind, website_property)
            genre_ids = read_genre_ids(entity)
            picture_url = read_photo_url(entity, picture_property)
            for mbid in held_mbids:
                self.add_item_to_entry(entries, genre_ids_by_mbid, mbid, links, genre_ids, picture_url)

    def add_item_to_entry(
        self,
        entries: dict[str, WikidataEntry],
        genre_ids_by_mbid: dict[str, list[str]],
        mbid: str,
        links: list[tuple[str, Any, dict[str, str]]],
        genre_ids: list[str],
        picture_url: str | None,
    ) -> None:
        if mbid not in entries:
            entries[mbid] = WikidataEntry()
        entry = entries[mbid]
        for provider, value, extras in links:
            add_link(entry, provider, value, extras)
        # The first picture found for an artist stays
        if entry.picture_url is None:
            entry.picture_url = picture_url
        if mbid not in genre_ids_by_mbid:
            genre_ids_by_mbid[mbid] = []
        genre_ids_by_mbid[mbid].extend(genre_ids)

    async def add_genres(
        self,
        entries: dict[str, WikidataEntry],
        genre_ids_by_mbid: dict[str, list[str]],
    ) -> None:
        all_genre_ids: list[str] = []
        for genre_ids in genre_ids_by_mbid.values():
            for genre_id in genre_ids:
                if genre_id not in all_genre_ids:
                    all_genre_ids.append(genre_id)
        # No genres, no request
        labels = await self.fetch_entities(all_genre_ids, "labels", {"languages": "en"})
        for mbid, genre_ids in genre_ids_by_mbid.items():
            entry = entries[mbid]
            for genre_id in genre_ids:
                name = read_english_label(labels, genre_id)
                if name is not None:
                    entry.add_genre(name)

    async def search_item_ids(self, id_property: str, mbids: list[str]) -> list[str]:
        item_ids: list[str] = []
        for batch in split_batches(mbids):
            statement = build_search_statement(id_property, batch)
            params: dict[str, str] = {
                "action": "query",
                "list": "search",
                "srnamespace": "0",
                "srlimit": str(BATCH_SIZE),
                "srprop": "",
                "srsearch": statement,
            }
            data = await self.get_json(params)
            for result in data["query"]["search"]:
                item_ids.append(result["title"])
        return item_ids

    async def fetch_entities(
        self,
        item_ids: list[str],
        props: str,
        extra_params: dict[str, str],
    ) -> dict[str, dict[str, Any]]:
        entities: dict[str, dict[str, Any]] = {}
        for batch in split_batches(item_ids):
            ids_text = "|".join(batch)
            params: dict[str, str] = {
                "action": "wbgetentities",
                "ids": ids_text,
                "props": props,
            }
            params.update(extra_params)
            data = await self.get_json(params)
            entities.update(data["entities"])
        return entities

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
