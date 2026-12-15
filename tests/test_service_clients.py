import asyncio
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock

# The settings and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db")
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from cashews import cache  # noqa: E402

from ov_radio.clients import base, musicbrainz  # noqa: E402
from ov_radio.clients.base import (  # noqa: E402
    SERVICE_INTERVALS,
    SERVICE_RETRIES,
    ServiceError,
    Throttle,
    get_service_throttle,
)
from ov_radio.clients.musicbrainz import MusicBrainzClient  # noqa: E402
from ov_radio.modules.metadata.acoustid.acoustid_client import AcoustIdClient  # noqa: E402
from ov_radio.modules.metadata.deezer.deezer_client import DeezerClient  # noqa: E402
from ov_radio.modules.metadata.wikidata.wikidata_client import WikidataClient  # noqa: E402

RECORDING_ID = "11111111-1111-1111-1111-111111111111"
OTHER_RECORDING_ID = "22222222-2222-2222-2222-222222222222"
GROUP_ID = "33333333-3333-3333-3333-333333333333"
DAY_SECONDS = 24 * 3600


class FakeAsyncio:
    # What base.py takes from asyncio, with a sleep that only writes down how long it was asked to sleep
    Lock = asyncio.Lock

    def __init__(self) -> None:
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


class FakeServer:
    # Answers each request with the next of its answers, the last one forever; an exception in the list is raised
    def __init__(self, answers: list[httpx.Response | Exception]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer: httpx.Response | Exception = self.answers[min(len(self.requests), len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


def instant_throttles() -> dict[str, Throttle]:
    # A throttle that never waits for each service
    throttles: dict[str, Throttle] = {}
    for service in SERVICE_INTERVALS:
        throttles[service] = Throttle(0)
    return throttles


def musicbrainz_client(server: FakeServer) -> MusicBrainzClient:
    client = MusicBrainzClient()
    client.http = httpx.AsyncClient(base_url=musicbrainz.URL, transport=httpx.MockTransport(server.handle))
    return client


def acoustid_client(server: FakeServer) -> AcoustIdClient:
    client = AcoustIdClient("key")
    client.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
    return client


class ServiceTablesTest(unittest.TestCase):
    def test_every_service_has_an_interval_and_attempts(self) -> None:
        self.assertEqual(set(SERVICE_INTERVALS), set(SERVICE_RETRIES))

    def test_the_paces_are_the_ones_the_clients_had(self) -> None:
        self.assertEqual(SERVICE_INTERVALS["musicbrainz"], 2.0)
        self.assertEqual(SERVICE_INTERVALS["acoustid"], 0.4)
        self.assertEqual(SERVICE_INTERVALS["wikidata"], 1.0)
        self.assertEqual(SERVICE_INTERVALS["deezer"], 1.0)
        self.assertEqual(SERVICE_INTERVALS["wikipedia"], 1.0)
        self.assertEqual(SERVICE_INTERVALS["commons"], 1.0)
        self.assertEqual(SERVICE_INTERVALS["coverartarchive"], 1.0)

    def test_an_unknown_service_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "No interval for the service nothing"):
            get_service_throttle("nothing")


class SharedPaceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        # Real throttles made from the table, on a clock that never moves and a sleep that only counts
        self.now: float = 100.0
        self.fake_asyncio = FakeAsyncio()
        for patcher in (
            mock.patch.dict(base.SERVICE_THROTTLES, {}, clear=True),
            mock.patch.object(base, "time", SimpleNamespace(monotonic=lambda: self.now)),
            mock.patch.object(base, "asyncio", self.fake_asyncio),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_throttle_of_a_service_is_one_for_the_process(self) -> None:
        self.assertIs(get_service_throttle("deezer"), get_service_throttle("deezer"))
        self.assertIsNot(get_service_throttle("deezer"), get_service_throttle("wikipedia"))

    async def test_two_clients_of_a_service_keep_one_pace(self) -> None:
        server = FakeServer([httpx.Response(200, json={"data": []})])
        first = DeezerClient()
        first.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        second = DeezerClient()
        second.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        await first.get("https://api.deezer.com/search/artist")
        self.assertEqual(self.fake_asyncio.sleeps, [])
        await second.get("https://api.deezer.com/search/artist")
        self.assertEqual(self.fake_asyncio.sleeps, [1.0])

    async def test_each_service_keeps_its_own_pace(self) -> None:
        server = FakeServer([httpx.Response(200, json={"data": []})])
        deezer = DeezerClient()
        deezer.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        wikidata = WikidataClient()
        wikidata.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        await deezer.get("https://api.deezer.com/search/artist")
        await wikidata.get("https://www.wikidata.org/w/api.php")
        self.assertEqual(self.fake_asyncio.sleeps, [])

    async def test_the_clients_of_musicbrainz_and_acoustid_use_their_own_interval(self) -> None:
        musicbrainz_server = FakeServer([httpx.Response(200, json={})])
        acoustid_server = FakeServer([httpx.Response(200, json={"status": "ok", "results": []})])
        for _ in range(2):
            async with musicbrainz_client(musicbrainz_server) as client:
                await client.get("recording")
            async with acoustid_client(acoustid_server) as other:
                await other.lookup("fingerprint", 100.0)
        self.assertEqual(len(self.fake_asyncio.sleeps), 2)
        self.assertAlmostEqual(self.fake_asyncio.sleeps[0], 2.0)
        self.assertAlmostEqual(self.fake_asyncio.sleeps[1], 0.4)

    async def test_the_pictures_of_commons_go_through_the_commons_throttle(self) -> None:
        commons = SimpleNamespace(wait=AsyncMock())
        wikidata_throttle = SimpleNamespace(wait=AsyncMock())
        server = FakeServer([httpx.Response(200, content=b"x", headers={"content-type": "image/jpeg"})])
        client = WikidataClient()
        client.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        with mock.patch.dict(base.SERVICE_THROTTLES, {"commons": commons, "wikidata": wikidata_throttle}):
            await client.picture("Some file.jpg")
        commons.wait.assert_awaited_once()
        wikidata_throttle.wait.assert_not_awaited()


class RetryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        # No waiting for the throttles, and a sleep that only writes down how long it was asked to sleep
        self.fake_asyncio = FakeAsyncio()
        for patcher in (
            mock.patch.dict(base.SERVICE_THROTTLES, instant_throttles()),
            mock.patch.object(base, "asyncio", self.fake_asyncio),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_musicbrainz_waits_what_a_429_says_and_tries_again(self) -> None:
        server = FakeServer([
            httpx.Response(429, headers={"retry-after": "7"}),
            httpx.Response(200, json={"id": "ok"}),
        ])
        async with musicbrainz_client(server) as client:
            data: dict = await client.get("recording")
        self.assertEqual(data, {"id": "ok"})
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(self.fake_asyncio.sleeps, [7.0])

    async def test_a_retry_after_can_be_an_http_date(self) -> None:
        date: str = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
        server = FakeServer([
            httpx.Response(429, headers={"retry-after": date}),
            httpx.Response(200, json={"id": "ok"}),
        ])
        async with musicbrainz_client(server) as client:
            await client.get("recording")
        self.assertEqual(len(self.fake_asyncio.sleeps), 1)
        self.assertGreater(self.fake_asyncio.sleeps[0], 20.0)
        self.assertLessEqual(self.fake_asyncio.sleeps[0], 30.0)

    async def test_a_503_without_retry_after_waits_five_seconds_per_attempt(self) -> None:
        server = FakeServer([
            httpx.Response(503),
            httpx.Response(503),
            httpx.Response(200, json={"id": "ok"}),
        ])
        async with musicbrainz_client(server) as client:
            data: dict = await client.get("recording")
        self.assertEqual(data, {"id": "ok"})
        self.assertEqual(self.fake_asyncio.sleeps, [5.0, 10.0])

    async def test_a_429_that_never_ends_is_a_service_error_after_four_attempts(self) -> None:
        server = FakeServer([httpx.Response(429, text="slow down")])
        async with musicbrainz_client(server) as client:
            with self.assertRaisesRegex(ServiceError, "musicbrainz 429: slow down"):
                await client.get("recording")
        self.assertEqual(len(server.requests), 4)
        self.assertEqual(self.fake_asyncio.sleeps, [5.0, 10.0, 15.0])

    async def test_a_network_error_is_tried_again(self) -> None:
        server = FakeServer([
            httpx.ConnectError("refused"),
            httpx.Response(200, json={"id": "ok"}),
        ])
        async with musicbrainz_client(server) as client:
            data: dict = await client.get("recording")
        self.assertEqual(data, {"id": "ok"})
        self.assertEqual(self.fake_asyncio.sleeps, [5.0])

    async def test_a_network_error_that_never_ends_is_a_service_error(self) -> None:
        server = FakeServer([httpx.ConnectError("refused")])
        async with musicbrainz_client(server) as client:
            with self.assertRaisesRegex(ServiceError, "musicbrainz: ConnectError: refused"):
                await client.get("recording")
        self.assertEqual(len(server.requests), 4)

    async def test_a_404_is_not_tried_again(self) -> None:
        server = FakeServer([httpx.Response(404)])
        async with musicbrainz_client(server) as client:
            self.assertEqual(await client.get("recording"), {})
        self.assertEqual(len(server.requests), 1)

    async def test_acoustid_tries_a_5xx_once_more(self) -> None:
        server = FakeServer([
            httpx.Response(500, text="broken"),
            httpx.Response(200, json={"status": "ok", "results": [{"id": "a"}]}),
        ])
        async with acoustid_client(server) as client:
            results: list[dict] = await client.lookup("fingerprint", 100.0)
        self.assertEqual(results, [{"id": "a"}])
        self.assertEqual(len(server.requests), 2)

    async def test_acoustid_gives_up_after_the_second_attempt(self) -> None:
        server = FakeServer([httpx.Response(500, text="broken")])
        async with acoustid_client(server) as client:
            with self.assertRaisesRegex(ServiceError, "acoustid 500: broken"):
                await client.lookup("fingerprint", 100.0)
        self.assertEqual(len(server.requests), 2)

    async def test_acoustid_tries_a_network_error_once_more(self) -> None:
        server = FakeServer([
            httpx.ReadTimeout("slow"),
            httpx.Response(200, json={"status": "ok", "results": []}),
        ])
        async with acoustid_client(server) as client:
            self.assertEqual(await client.lookup("fingerprint", 100.0), [])
        self.assertEqual(len(server.requests), 2)

    async def test_acoustid_does_not_try_a_refusal_again(self) -> None:
        server = FakeServer([httpx.Response(400, json={"status": "error"})])
        async with acoustid_client(server) as client:
            with self.assertRaisesRegex(ServiceError, "acoustid 400"):
                await client.lookup("fingerprint", 100.0)
        self.assertEqual(len(server.requests), 1)

    async def test_the_other_services_make_one_attempt(self) -> None:
        server = FakeServer([httpx.Response(503, text="busy")])
        client = DeezerClient()
        client.http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
        with self.assertRaisesRegex(ServiceError, "deezer 503: busy"):
            await client.get("https://api.deezer.com/search/artist")
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(self.fake_asyncio.sleeps, [])


class MusicBrainzCacheTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        for patcher in (
            mock.patch.dict(base.SERVICE_THROTTLES, instant_throttles()),
            mock.patch.object(base, "asyncio", FakeAsyncio()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        cache.setup("mem://")
        await cache.clear()

    async def test_the_second_lookup_of_an_id_does_not_reach_the_server(self) -> None:
        server = FakeServer([httpx.Response(200, json={"genres": [{"name": "rock", "count": 3}]})])
        async with musicbrainz_client(server) as client:
            first: list[dict] = await client.genres("release-group", GROUP_ID)
            second: list[dict] = await client.genres("release-group", GROUP_ID)
        self.assertEqual(first, [{"name": "rock", "count": 3}])
        self.assertEqual(second, first)
        self.assertEqual(len(server.requests), 1)

    async def test_an_answer_stays_thirty_days_and_a_404_one_day(self) -> None:
        found = FakeServer([httpx.Response(200, json={"relations": [{"type": "wikidata"}]})])
        async with musicbrainz_client(found) as client:
            await client.url_relations("artist", RECORDING_ID)
        self.assertLessEqual(await cache.get_expire("musicbrainz:url-rels:" + RECORDING_ID), 30 * DAY_SECONDS)
        self.assertGreater(await cache.get_expire("musicbrainz:url-rels:" + RECORDING_ID), 29 * DAY_SECONDS)
        missing = FakeServer([httpx.Response(404)])
        async with musicbrainz_client(missing) as client:
            self.assertEqual(await client.url_relations("artist", OTHER_RECORDING_ID), [])
            self.assertEqual(await client.url_relations("artist", OTHER_RECORDING_ID), [])
        self.assertEqual(len(missing.requests), 1)
        self.assertLessEqual(await cache.get_expire("musicbrainz:url-rels:" + OTHER_RECORDING_ID), DAY_SECONDS)
        self.assertGreater(await cache.get_expire("musicbrainz:url-rels:" + OTHER_RECORDING_ID), DAY_SECONDS - 60)

    async def test_an_error_is_not_kept(self) -> None:
        server = FakeServer([
            httpx.Response(500, text="broken"),
            httpx.Response(200, json={"genres": [{"name": "rock", "count": 1}]}),
        ])
        async with musicbrainz_client(server) as client:
            with self.assertRaises(ServiceError):
                await client.genres("release-group", GROUP_ID)
            self.assertIsNone(await cache.get("musicbrainz:genres:" + GROUP_ID))
            self.assertEqual(await client.genres("release-group", GROUP_ID), [{"name": "rock", "count": 1}])
        self.assertEqual(len(server.requests), 2)

    async def test_a_text_search_is_not_kept(self) -> None:
        server = FakeServer([httpx.Response(200, json={"recordings": []})])
        async with musicbrainz_client(server) as client:
            await client.search_recordings("Title", "Artist")
            await client.search_recordings("Title", "Artist")
        self.assertEqual(len(server.requests), 2)

    async def test_recordings_are_kept_one_by_one(self) -> None:
        recording: dict = {"id": RECORDING_ID, "title": "Song"}
        server = FakeServer([httpx.Response(200, json={"recordings": [recording]})])
        async with musicbrainz_client(server) as client:
            self.assertEqual(await client.recordings([RECORDING_ID]), {RECORDING_ID: recording})
            self.assertEqual(await client.recordings([RECORDING_ID]), {RECORDING_ID: recording})
            self.assertEqual(len(server.requests), 1)
            # An id the index does not have is kept as missing; only the new one is asked
            self.assertEqual(await client.recordings([RECORDING_ID, OTHER_RECORDING_ID]), {RECORDING_ID: recording})
            self.assertEqual(len(server.requests), 2)
            self.assertNotIn(RECORDING_ID, server.requests[1].url.params["query"])
            self.assertIn(OTHER_RECORDING_ID, server.requests[1].url.params["query"])
            await client.recordings([OTHER_RECORDING_ID])
        self.assertEqual(len(server.requests), 2)


if __name__ == "__main__":
    unittest.main()
