from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from typing import Any

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_artist, create_song
from ov_radio.testing.http_test_case import HttpTestCase

TITLES = ["Alma", "Bruma", "Cielo", "Duna", "Eco"]


class TestListPages(HttpTestCase):
    # One filter, three ways of cutting it: by cursor, by offset and by page

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        artist_id = await create_artist("Vetusta Morla")
        self.song_ids = []
        for title in TITLES:
            self.song_ids.append(await create_song(title, artist_id))
        await create_song("Fuera", None)

    async def list_songs(self, list_filter: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
        async with session_factory() as session:
            result = await SongService(session).list_models(list_filter, page)
        ids = []
        for song in result["items"]:
            ids.append(song.id)
        result["items"] = ids
        return result

    def build_artist_filter(self, sort: str) -> dict[str, Any]:
        # The songs of the artist, in the sort asked
        return {
            "search": "vetusta",
            "sort": sort,
        }

    async def test_offset_gives_the_rows_of_the_cursor(self) -> None:
        list_filter = self.build_artist_filter("title")
        by_cursor = await self.list_songs(list_filter, {"limit": 50})
        first_offset_page = {
            "offset": 0,
            "limit": 2,
        }
        second_offset_page = {
            "offset": 2,
            "limit": 2,
        }
        first = await self.list_songs(list_filter, first_offset_page)
        second = await self.list_songs(list_filter, second_offset_page)
        self.assertEqual(by_cursor["items"], self.song_ids)
        self.assertEqual(first["items"] + second["items"], self.song_ids[:4])
        self.assertEqual(first["total"], 5)
        self.assertNotIn("next_cursor", first)

    async def test_page_counts_its_pages(self) -> None:
        list_filter = self.build_artist_filter("title")
        page = {
            "page": 3,
            "per_page": 2,
        }
        result = await self.list_songs(list_filter, page)
        self.assertEqual(result["items"], [self.song_ids[4]])
        self.assertEqual(result["page"], 3)
        self.assertEqual(result["last_page"], 3)

    async def test_the_filter_is_the_same_for_every_way(self) -> None:
        list_filter = {
            "filters": {
                "without_artist": True,
            },
        }
        offset_page = {
            "offset": 0,
            "limit": 10,
        }
        page_page = {
            "page": 1,
            "per_page": 10,
        }
        by_cursor = await self.list_songs(list_filter, {})
        by_offset = await self.list_songs(list_filter, offset_page)
        by_page = await self.list_songs(list_filter, page_page)
        self.assertEqual(by_cursor["total"], 1)
        self.assertEqual(by_cursor["items"], by_offset["items"])
        self.assertEqual(by_offset["items"], by_page["items"])

    async def test_random_goes_by_offset_but_not_by_cursor(self) -> None:
        list_filter = self.build_artist_filter("random")
        offset_page = {
            "offset": 0,
            "limit": 10,
        }
        result = await self.list_songs(list_filter, offset_page)
        self.assertEqual(sorted(result["items"]), self.song_ids)
        with self.assertRaisesRegex(ValueError, "random"):
            await self.list_songs(list_filter, {})

    async def test_a_bad_page_number_is_refused(self) -> None:
        bad_page = {
            "offset": -1,
        }
        with self.assertRaisesRegex(ValueError, "offset"):
            await self.list_songs({}, bad_page)

    async def test_the_route_takes_filter_and_page(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        body = {
            "filter": {
                "search": "vetusta",
                "sort": "title",
            },
            "page": {
                "offset": 1,
                "limit": 2,
            },
        }
        response = await self.client.request("QUERY", "/songs/list", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        titles = []
        for item in response.json()["items"]:
            titles.append(item["title"])
        self.assertEqual(titles, ["Bruma", "Cielo"])
        self.assertEqual(response.json()["total"], 5)

    async def test_the_route_refuses_a_page_too_big(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        body = {
            "page": {
                "limit": 501,
            },
        }
        response = await self.client.request("QUERY", "/songs/list", json=body)
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
