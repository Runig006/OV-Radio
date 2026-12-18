import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import httpx

from ov_radio.testing.module_folders import register_external_keys

from ..clients import wikidata_client
from ..clients.wikidata_client import WikidataClient, read_values

MODULE_DIR = Path(__file__).resolve().parents[1]
ARTIST_MBID = "11111111-1111-1111-1111-111111111111"
ALBUM_MBID = "22222222-2222-2222-2222-222222222222"


def claim(value: Any, rank: str = "normal", snaktype: str = "value") -> dict[str, Any]:
    mainsnak = {
        "snaktype": snaktype,
    }
    if snaktype == "value":
        mainsnak["datavalue"] = {"value": value}
    return {
        "rank": rank,
        "mainsnak": mainsnak,
    }


ARTIST_ENTITY = {
    "claims": {
        "P434": [claim(ARTIST_MBID)],
        "P1902": [claim("spotifyartist")],
        "P856": [claim("https://old.example", "normal"), claim("https://band.example", "preferred")],
        "P136": [claim({"id": "Q11399"}), claim({"id": "Q0"}, "deprecated")],
    },
    "sitelinks": {
        "enwiki": {"url": "https://en.wikipedia.org/wiki/Band"},
        "eswiki": {"url": "https://es.wikipedia.org/wiki/Banda"},
    },
}
ALBUM_ENTITY = {
    "claims": {
        "P436": [claim(ALBUM_MBID)],
    },
    "sitelinks": [],
}


class TestWikidataClient(unittest.IsolatedAsyncioTestCase):
    # The API is a fake that answers by the action and the statement asked; the waits are recorded, not slept

    async def asyncSetUp(self) -> None:
        # The links are built with the keys of the module, as the registry gives them
        register_external_keys(MODULE_DIR)
        self.requests: list[httpx.Request] = []
        self.busy_answers: list[httpx.Response] = []
        self.delays: list[float] = []

        async def sleep(seconds: float) -> None:
            self.delays.append(seconds)

        patcher = mock.patch.object(wikidata_client.asyncio, "sleep", sleep)
        patcher.start()
        self.addCleanup(patcher.stop)
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(self.answer))
        self.addAsyncCleanup(http_client.aclose)
        self.client = WikidataClient(http_client)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.busy_answers:
            return self.busy_answers.pop(0)
        params = request.url.params
        if params["action"] == "query":
            titles = []
            if "P434=" + ARTIST_MBID in params["srsearch"]:
                titles.append({"title": "Q1"})
            if "P436=" + ALBUM_MBID in params["srsearch"]:
                titles.append({"title": "Q2"})
            return httpx.Response(200, json={"query": {"search": titles}})
        entities = {}
        for item_id in params["ids"].split("|"):
            if item_id == "Q1":
                entities["Q1"] = ARTIST_ENTITY
            elif item_id == "Q2":
                entities["Q2"] = ALBUM_ENTITY
            elif item_id == "Q11399":
                entities["Q11399"] = {"labels": {"en": {"value": "rock music"}}}
        return httpx.Response(200, json={"entities": entities})

    def list_ids(self, entry: Any) -> list[tuple[str, str, dict]]:
        found = []
        for external_id in entry.external_ids:
            found.append((external_id["provider"], external_id["external_id"], external_id["extras"]))
        return found

    async def test_the_links_and_genres_of_an_artist_and_an_album(self) -> None:
        entries = await self.client.find_entries([ARTIST_MBID, "not-an-id"], [ALBUM_MBID])

        self.assertEqual(set(entries), {ARTIST_MBID, ALBUM_MBID})
        self.assertEqual(self.list_ids(entries[ARTIST_MBID]), [
            ("wikidata.org", "Q1", {}),
            ("spotify.com", "artist:spotifyartist", {}),
            ("official_website", "https://band.example", {}),
            ("wikipedia.org", "es:Banda", {}),
            ("wikipedia.org", "en:Band", {}),
        ])
        self.assertEqual(entries[ARTIST_MBID].genres, ["rock music"])
        self.assertEqual(self.list_ids(entries[ALBUM_MBID]), [("wikidata.org", "Q2", {})])
        self.assertEqual(entries[ALBUM_MBID].genres, [])
        for request in self.requests:
            self.assertEqual(request.url.params["format"], "json")

    async def test_nothing_valid_asks_nothing(self) -> None:
        self.assertEqual(await self.client.find_entries(["not-an-id"], []), {})
        self.assertEqual(self.requests, [])

    async def test_a_busy_api_is_asked_again_after_its_wait(self) -> None:
        self.busy_answers = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(503)]
        entries = await self.client.find_entries([ARTIST_MBID], [])
        self.assertIn(ARTIST_MBID, entries)
        self.assertEqual(self.delays, [7, wikidata_client.DEFAULT_RETRY_SECONDS])

    async def test_an_error_of_the_api_is_raised(self) -> None:
        self.busy_answers = [httpx.Response(200, json={"error": {"info": "bad request"}})]
        with self.assertRaisesRegex(RuntimeError, "Wikidata answered with an error: bad request"):
            await self.client.find_entries([ARTIST_MBID], [])

    def test_deprecated_and_empty_claims_are_left_out(self) -> None:
        entity = {
            "claims": {
                "P1": [claim("a"), claim("b", "deprecated"), claim(None, "normal", "novalue")],
            },
        }
        self.assertEqual(read_values(entity, "P1"), ["a"])
        self.assertEqual(read_values({"claims": []}, "P1"), [])


if __name__ == "__main__":
    unittest.main()
