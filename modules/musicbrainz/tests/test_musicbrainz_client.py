import ov_radio.testing.test_environment  # noqa: F401

import time
import unittest
from unittest import mock

import httpx

from ..clients import musicbrainz_client
from ..clients.musicbrainz_client import MusicbrainzClient
from ..clients.musicbrainz_down_error import MusicbrainzDownError
from ..clients.musicbrainz_error import MusicbrainzError
from ..clients.request_pacer import RequestPacer

RECORDING_ID = "33333333-3333-3333-3333-333333333333"


class TestMusicbrainzClient(unittest.IsolatedAsyncioTestCase):
    # The web service is a fake that answers what the test lines up; the waits are recorded, not slept

    async def asyncSetUp(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: list[httpx.Response | Exception] = []
        self.delays: list[float] = []

        async def sleep(seconds: float) -> None:
            self.delays.append(seconds)

        patcher = mock.patch.object(musicbrainz_client.asyncio, "sleep", sleep)
        patcher.start()
        self.addCleanup(patcher.stop)
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(self.answer))
        self.addAsyncCleanup(http_client.aclose)
        self.client = MusicbrainzClient(http_client, RequestPacer(0))

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def test_a_search_quotes_the_title_and_the_artists(self) -> None:
        self.answers = [httpx.Response(200, json={"recordings": [{"id": "a"}]})]
        recordings = await self.client.search_recordings('Say "Hi"', ["Ada", "Bo"])
        self.assertEqual(recordings, [{"id": "a"}])
        params = self.requests[0].url.params
        self.assertEqual(params["query"], 'recording:"Say \\"Hi\\"" AND artist:("Ada" OR "Bo")')
        self.assertEqual(params["limit"], "50")
        self.assertEqual(self.requests[0].url.path, "/ws/2/recording")

    async def test_a_search_without_artists_asks_for_more_recordings(self) -> None:
        self.answers = [httpx.Response(200, json={"recordings": []})]
        await self.client.search_recordings("Song", [])
        self.assertEqual(self.requests[0].url.params["query"], 'recording:"Song"')
        self.assertEqual(self.requests[0].url.params["limit"], "100")

    async def test_an_isrc_is_cleaned(self) -> None:
        self.answers = [httpx.Response(200, json={"recordings": []})]
        await self.client.search_recordings_by_isrc("es-123 45.67890")
        self.assertEqual(self.requests[0].url.params["query"], "isrc:ES1234567890")

    async def test_a_recording_is_read_with_its_includes(self) -> None:
        self.answers = [httpx.Response(200, json={"id": RECORDING_ID})]
        self.assertEqual(await self.client.read_recording(RECORDING_ID), {"id": RECORDING_ID})
        self.assertEqual(self.requests[0].url.path, "/ws/2/recording/" + RECORDING_ID)
        self.assertIn("url-rels", self.requests[0].url.params["inc"])

    async def test_a_refusal_is_not_tried_again(self) -> None:
        self.answers = [httpx.Response(404)]
        with self.assertRaisesRegex(MusicbrainzError, "MusicBrainz answered with status 404"):
            await self.client.read_recording(RECORDING_ID)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.delays, [])

    async def test_a_busy_answer_is_tried_again_after_its_wait(self) -> None:
        self.answers = [
            httpx.Response(503),
            httpx.Response(429, headers={"Retry-After": "10"}),
            httpx.Response(429, headers={"Retry-After": "300"}),
            httpx.ConnectError("refused"),
            httpx.Response(200, json={"id": RECORDING_ID}),
        ]
        self.assertEqual(await self.client.read_recording(RECORDING_ID), {"id": RECORDING_ID})
        # The own wait, a longer Retry-After, a Retry-After cut to the maximum, the own wait after a network error
        self.assertEqual(self.delays, [1, 10, 30, 8])

    async def test_a_site_that_never_answers_is_down(self) -> None:
        self.answers = []
        for attempt in range(musicbrainz_client.MAX_ATTEMPTS):
            self.answers.append(httpx.Response(503))
        with self.assertRaisesRegex(MusicbrainzDownError, "MusicBrainz does not answer: status 503"):
            await self.client.read_recording(RECORDING_ID)
        self.assertEqual(len(self.requests), musicbrainz_client.MAX_ATTEMPTS)
        self.assertEqual(self.delays, list(musicbrainz_client.RETRY_DELAYS))


class TestRequestPacer(unittest.IsolatedAsyncioTestCase):

    async def test_two_turns_are_apart_by_its_seconds(self) -> None:
        pacer = RequestPacer(0.05)
        await pacer.wait_turn()
        started = time.monotonic()
        await pacer.wait_turn()
        self.assertGreaterEqual(time.monotonic() - started, 0.04)


if __name__ == "__main__":
    unittest.main()
