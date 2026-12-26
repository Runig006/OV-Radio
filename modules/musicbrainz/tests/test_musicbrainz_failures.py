import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path
from unittest import mock

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import InfoStatus
from ov_radio.modules.module_context import ModuleContext
from ov_radio.services.files.file_service import FileService
from ov_radio.testing.catalog_samples import SAMPLE_DURATION, create_artist, create_song, find_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..clients import musicbrainz_client
from ..clients.request_pacer import RequestPacer
from ..tagging.pack_tagger import PackTagger
from ..tagging.song_tagger import SongTagger

MODULE_DIR = Path(__file__).resolve().parents[1]
SETTINGS = {
    "contact": "test@example.com",
    "merge_songs": True,
}
# The retries of MusicBrainz wait nothing in the tests
NO_RETRY_DELAYS = (0, 0, 0, 0, 0, 0)


async def skip_turn(self: RequestPacer) -> None:
    return None


def list_queries(requests: list[httpx.Request]) -> list[str]:
    queries = []
    for request in requests:
        queries.append(request.url.params["query"])
    return queries


def has_title(queries: list[str], title: str) -> bool:
    for query in queries:
        if '"' + title + '"' in query:
            return True
    return False


class TestMusicbrainzFailures(ModuleTestCase):
    # The web service of MusicBrainz is a fake: the status answered depends on the title searched. The songs have no
    # file, so the measured duration is faked too
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.default_status = 200
        self.status_by_title: dict[str, int] = {}
        self.artist_id = await create_artist("Artist")

        def build_http_client(tagger: object, contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        patchers = [
            mock.patch.object(RequestPacer, "wait_turn", skip_turn),
            mock.patch.object(musicbrainz_client, "RETRY_DELAYS", NO_RETRY_DELAYS),
            mock.patch.object(PackTagger, "build_http_client", build_http_client),
            mock.patch.object(FileService, "measure_duration", return_value=SAMPLE_DURATION),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        query = request.url.params["query"]
        for title, status in self.status_by_title.items():
            if '"' + title + '"' in query:
                return httpx.Response(status)
        if self.default_status != 200:
            return httpx.Response(self.default_status)
        return httpx.Response(200, json={"recordings": []})

    async def process(self, song_ids: list[int]) -> dict[int, str]:
        async with session_factory() as session:
            # The songs that failed, by id, with the error
            processed = await self.module.process_songs(song_ids, ModuleContext(session, SETTINGS, {}, None))
            return processed.failed

    async def test_a_bad_answer_fails_only_its_song(self) -> None:
        bad_id = await create_song("Bad Song", self.artist_id)
        good_id = await create_song("Good Song", self.artist_id)
        self.status_by_title = {"Bad Song": 400}

        error_by_song_id = await self.process([bad_id, good_id])

        self.assertEqual(error_by_song_id, {bad_id: "MusicBrainz answered with status 400"})
        self.assertEqual((await find_song(bad_id)).info_status, InfoStatus.FAILED)
        # The next song is still looked for, and it is not failed
        self.assertTrue(has_title(list_queries(self.requests), "Good Song"))
        self.assertNotEqual((await find_song(good_id)).info_status, InfoStatus.FAILED)

    async def test_a_site_that_is_down_fails_the_rest(self) -> None:
        first_id = await create_song("First Song", self.artist_id)
        second_id = await create_song("Second Song", self.artist_id)
        self.default_status = 503

        error_by_song_id = await self.process([first_id, second_id])

        self.assertEqual(set(error_by_song_id.keys()), {first_id, second_id})
        self.assertTrue(error_by_song_id[first_id].startswith("MusicBrainz does not answer"))
        # Only the retries of the first song are sent: the loop stops there
        self.assertEqual(len(self.requests), musicbrainz_client.MAX_ATTEMPTS)
        self.assertEqual((await find_song(second_id)).info_status, InfoStatus.FAILED)

    async def test_unsure_song_is_searched_again_and_tagged_one_is_not(self) -> None:
        unsure_id = await create_song("Unsure Song", self.artist_id)
        tagged_id = await create_song("Tagged Song", self.artist_id)
        await save_song_values(unsure_id, {"info_status": InfoStatus.UNSURE})
        await save_song_values(tagged_id, {"info_status": InfoStatus.TAGGED})

        await self.process([unsure_id, tagged_id])

        queries = list_queries(self.requests)
        self.assertTrue(has_title(queries, "Unsure Song"))
        self.assertFalse(has_title(queries, "Tagged Song"))

    async def test_a_blocked_song_is_not_searched(self) -> None:
        blocked_id = await create_song("Blocked Song", self.artist_id)
        free_id = await create_song("Free Song", self.artist_id)
        await save_song_values(blocked_id, {"block_meta": True})

        error_by_song_id = await self.process([blocked_id, free_id])

        self.assertNotIn(blocked_id, error_by_song_id)
        queries = list_queries(self.requests)
        self.assertFalse(has_title(queries, "Blocked Song"))
        self.assertTrue(has_title(queries, "Free Song"))
        self.assertEqual((await find_song(blocked_id)).info_status, InfoStatus.PENDING)

    async def test_a_song_blocked_before_the_save_is_left_untouched(self) -> None:
        song_id = await create_song("Blocked Later", self.artist_id)
        await save_song_values(song_id, {"block_meta": True})

        async with session_factory() as session:
            await SongTagger(session, "musicbrainz", True, self.module.module_comments).save_doubts({song_id: "Not sure"})
        async with session_factory() as session:
            await SongTagger(session, "musicbrainz", True, self.module.module_comments).save_failures({song_id: "Not found"})

        song = await find_song(song_id)
        self.assertEqual(song.info_status, InfoStatus.PENDING)
        self.assertIsNone(song.module_comments)


if __name__ == "__main__":
    unittest.main()
