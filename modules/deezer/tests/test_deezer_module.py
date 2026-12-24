import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import time
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from sqlalchemy import func, select

from ov_radio.database import session_factory
from ov_radio.models.song import Song
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_call import ModuleCall
from ov_radio.testing.module_test_case import ModuleTestCase

from ..clients import deezer_client
from ..clients.deezer_client import DeezerClient
from ..clients.deezer_error import DeezerError

MODULE_DIR = Path(__file__).resolve().parents[1]
MODULE_LOGGER = "ov_radio_loaded_modules.deezer"
SETTINGS: dict[str, str] = {}
ARTIST_ID = 27


def build_track(title: str, artist: str = "Daft Punk", artist_id: int = ARTIST_ID, album: str | None = "Discovery",
                duration: int = 320) -> dict[str, Any]:
    # A track as Deezer answers it, with the fields the module reads and some it does not
    artist_row = {
        "id": artist_id,
        "name": artist,
    }
    track = {
        "id": 1,
        "title": title,
        "duration": duration,
        "artist": artist_row,
    }
    if album is not None:
        track["album"] = {
            "id": 5,
            "title": album,
        }
    return track


def build_seed(title: str = "One More Time", artists: list[str] | None = None) -> Song:
    # A temporary song, never saved, as the autodiscover builds it: the artists are names in its hint
    if artists is None:
        artists = ["Daft Punk"]
    hint = {
        "title": title,
        "artists": artists,
    }
    return Song(title=title, duration=320, info_hint=hint, external_ids=[])


class TestDeezerModule(ModuleTestCase):
    # Deezer is a fake: it answers what the test put in search_answer and radio_answer, and keeps the requests

    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.request_times: list[float] = []
        self.search_answer: dict[str, Any] = {"data": [build_track("One More Time")]}
        self.radio_answer: dict[str, Any] = {"data": []}
        self.status = 200
        self.pause_seconds = 0.0
        self.active_count = 0
        self.most_active_count = 0
        # The calls are spaced by half a second in the app; the tests do not wait for it unless they are about it
        self.app_interval = deezer_client.CALL_INTERVAL_SECONDS
        patcher = mock.patch.object(deezer_client, "CALL_INTERVAL_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        await self.module.client.close()
        self.module.client = DeezerClient(httpx.AsyncClient(transport=httpx.MockTransport(self.answer_request), timeout=30))
        self.addAsyncCleanup(self.module.client.close)

    async def answer_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.request_times.append(time.monotonic())
        self.active_count += 1
        self.most_active_count = max(self.most_active_count, self.active_count)
        await asyncio.sleep(self.pause_seconds)
        self.active_count -= 1
        if self.status != 200:
            return httpx.Response(self.status)
        if request.url.path == "/search":
            return httpx.Response(200, json=self.search_answer)
        return httpx.Response(200, json=self.radio_answer)

    async def list_suggested_songs(self, seed: Song, limit: int = 10) -> list[Song]:
        async with session_factory() as session:
            return await self.module.suggest_songs(seed, limit, ModuleCall(session, SETTINGS, {}))

    def test_it_is_a_module_that_suggests_and_nothing_else(self) -> None:
        self.assertTrue(self.module.has_capability(ModuleCapability.SUGGEST))
        for capability in (ModuleCapability.DOWNLOAD, ModuleCapability.META, ModuleCapability.FIND_SONG):
            self.assertFalse(self.module.has_capability(capability))

    async def test_the_radio_of_the_artist_the_search_finds_gives_the_wanted_songs_without_the_seed(self) -> None:
        self.search_answer = {"data": [
            build_track("One More Time", "Another Band", 99),
            build_track("One More Time", "daft PUNK"),
        ]}
        self.radio_answer = {"data": [
            build_track("ONE more time"),
            build_track("Around the World", "Daft Punk", ARTIST_ID, "Homework", 429),
            build_track("Vanille fraise", "L'Impératrice", 4043887, None, 238),
        ]}

        songs = await self.list_suggested_songs(build_seed())

        self.assertEqual([request.url.path for request in self.requests], ["/search", f"/artist/{ARTIST_ID}/radio"])
        self.assertEqual(self.requests[0].url.params["q"], 'artist:"Daft Punk" track:"One More Time"')
        self.assertEqual(self.requests[1].url.params["limit"], "11")
        self.assertEqual([song.title for song in songs], ["Around the World", "Vanille fraise"])
        self.assertEqual([song.duration for song in songs], [429, 238])
        self.assertEqual(songs[0].info_hint, {
            "title": "Around the World",
            "artists": ["Daft Punk"],
            "album": "Homework",
        })
        self.assertEqual(songs[1].info_hint, {
            "title": "Vanille fraise",
            "artists": ["L'Impératrice"],
        })
        self.assertEqual([song.external_ids for song in songs], [[], []])
        self.assertIsNone(songs[0].id)

    async def test_nothing_is_saved(self) -> None:
        self.radio_answer = {"data": [build_track("Around the World")]}

        await self.list_suggested_songs(build_seed())

        async with session_factory() as session:
            self.assertEqual(await session.scalar(select(func.count()).select_from(Song)), 0)

    async def test_the_suggestions_are_cut_to_the_limit(self) -> None:
        self.radio_answer = {"data": [build_track(f"Title {number}") for number in range(6)]}

        songs = await self.list_suggested_songs(build_seed(), 3)

        self.assertEqual([song.title for song in songs], ["Title 0", "Title 1", "Title 2"])

    async def test_a_quote_in_the_names_does_not_end_the_phrase_of_the_search(self) -> None:
        await self.list_suggested_songs(build_seed('Say "Hi"', ['The "Band"']))

        self.assertEqual(self.requests[0].url.params["q"], 'artist:"The  Band " track:"Say  Hi "')

    async def test_a_seed_that_deezer_does_not_know_has_no_suggestions_and_leaves_a_log_line(self) -> None:
        self.search_answer = {"data": [build_track("One More Time", "Another Band", 99)]}

        with self.assertLogs(MODULE_LOGGER, level="INFO") as logs:
            songs = await self.list_suggested_songs(build_seed())

        self.assertEqual(songs, [])
        self.assertEqual(len(self.requests), 1)
        self.assertIn("Daft Punk - One More Time is not on Deezer", logs.output[0])

    async def test_a_seed_without_artist_asks_nothing(self) -> None:
        with self.assertLogs(MODULE_LOGGER, level="INFO"):
            songs = await self.list_suggested_songs(build_seed(artists=[]))

        self.assertEqual(songs, [])
        self.assertEqual(self.requests, [])

    async def test_an_error_answered_with_status_200_is_raised_with_its_text(self) -> None:
        error = {
            "type": "DataException",
            "message": "no data",
            "code": 800,
        }
        self.search_answer = {"error": error}

        with self.assertRaises(DeezerError) as caught:
            await self.list_suggested_songs(build_seed())

        self.assertEqual(str(caught.exception), "no data")
        self.assertEqual(caught.exception.code, 800)

    async def test_the_quota_error_is_raised_with_its_text_and_its_code(self) -> None:
        error = {
            "type": "Exception",
            "message": "Quota limit exceeded",
            "code": 4,
        }
        self.radio_answer = {"error": error}

        with self.assertRaises(DeezerError) as caught:
            await self.list_suggested_songs(build_seed())

        self.assertEqual(str(caught.exception), "Quota limit exceeded")
        self.assertEqual(caught.exception.code, 4)

    async def test_a_status_that_is_not_200_is_an_error(self) -> None:
        self.status = 503

        with self.assertRaises(httpx.HTTPStatusError):
            await self.list_suggested_songs(build_seed())

    async def test_the_calls_are_one_at_a_time_and_half_a_second_apart(self) -> None:
        # The interval of the app, not the one of the tests
        self.assertEqual(self.app_interval, 0.5)
        with mock.patch.object(deezer_client, "CALL_INTERVAL_SECONDS", 0.5):
            self.pause_seconds = 0.05
            await asyncio.gather(self.list_suggested_songs(build_seed()), self.list_suggested_songs(build_seed("Other")))

        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.most_active_count, 1)
        for before, after in zip(self.request_times, self.request_times[1:]):
            self.assertGreaterEqual(after - before, 0.5)
