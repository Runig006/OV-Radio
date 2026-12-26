import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.modules.module_context import ModuleContext
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.files.image_saver import ImageSaver
from ov_radio.testing.catalog_samples import create_song, make_external_id, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..tagging.wikidata_tagger import WikidataTagger

MODULE_DIR = Path(__file__).resolve().parents[1]
MUSICBRAINZ_DIR = Path(__file__).resolve().parents[2] / "musicbrainz"
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
FIRST_MBID = "11111111-1111-1111-1111-111111111111"
SECOND_MBID = "22222222-2222-2222-2222-222222222222"
FIRST_ITEM_ID = "Q1"
SECOND_ITEM_ID = "Q2"
FIRST_PICTURE = "First band.jpg"
SECOND_PICTURE = "Second band.jpg"
SETTINGS = {
    "contact": "test@example.com",
}
# The saving of a photo is faked, so the bytes only need to be there
PHOTO_BYTES = b"fake photo"


async def create_artist_with_mbid(name: str, mbid: str) -> int:
    item = {
        "name": name,
        "external_ids": [make_external_id(MUSICBRAINZ_PROVIDER, "artist", mbid)],
    }
    async with session_factory() as session:
        artists = await ArtistService(session).save([item])
    return artists[0].id


def claim(value: Any) -> dict[str, Any]:
    return {
        "rank": "normal",
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {"value": value},
        },
    }


class TestArtistPhotos(ModuleTestCase):
    # Wikidata and Wikimedia Commons are fakes: the artists are found by their MusicBrainz id, each with one picture
    MODULE_DIR = MODULE_DIR
    KEY_MODULE_DIRS = (MUSICBRAINZ_DIR,)

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.saved: list[tuple[int, str]] = []
        self.first_artist_id = await create_artist_with_mbid("First artist", FIRST_MBID)
        self.second_artist_id = await create_artist_with_mbid("Second artist", SECOND_MBID)
        self.first_song_id = await create_song("Song of first", self.first_artist_id)
        self.second_song_id = await create_song("Song of second", self.second_artist_id)

        def build_http_client(tagger: object, contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        async def save_image(saver: ImageSaver, service: object, row_id: int, column: str, path: Path) -> None:
            self.saved.append((row_id, column))

        patchers = [
            mock.patch.object(WikidataTagger, "build_http_client", build_http_client),
            mock.patch.object(ImageSaver, "save_image", save_image),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "commons.wikimedia.org":
            return httpx.Response(200, content=PHOTO_BYTES)
        params = request.url.params
        if params["action"] == "query":
            titles = []
            if "P434=" + FIRST_MBID in params["srsearch"]:
                titles.append({"title": FIRST_ITEM_ID})
            if "P434=" + SECOND_MBID in params["srsearch"]:
                titles.append({"title": SECOND_ITEM_ID})
            return httpx.Response(200, json={"query": {"search": titles}})
        entities = {}
        for item_id in params["ids"].split("|"):
            if item_id == FIRST_ITEM_ID:
                entities[item_id] = self.build_entity(FIRST_MBID, FIRST_PICTURE)
            if item_id == SECOND_ITEM_ID:
                entities[item_id] = self.build_entity(SECOND_MBID, SECOND_PICTURE)
        return httpx.Response(200, json={"entities": entities})

    def build_entity(self, mbid: str, picture: str) -> dict[str, Any]:
        return {
            "claims": {
                "P434": [claim(mbid)],
                "P18": [claim(picture)],
            },
        }

    async def process(self, song_ids: list[int]) -> dict[int, str]:
        async with session_factory() as session:
            # The songs that failed, by id, with the error
            processed = await self.module.process_songs(song_ids, ModuleContext(session, SETTINGS, {}, None))
            return processed.failed

    async def test_a_photo_is_saved_for_an_artist_without_image(self) -> None:
        error_by_song_id = await self.process([self.first_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.first_artist_id, "image")])
        commons_urls = [str(request.url) for request in self.requests if request.url.host == "commons.wikimedia.org"]
        self.assertEqual(len(commons_urls), 1)
        self.assertIn("First%20band.jpg", commons_urls[0])

    async def test_a_blocked_song_is_skipped(self) -> None:
        await save_song_values(self.first_song_id, {"block_meta": True})

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.second_artist_id, "image")])
        for request in self.requests:
            self.assertNotIn(FIRST_MBID, str(request.url))


if __name__ == "__main__":
    unittest.main()
