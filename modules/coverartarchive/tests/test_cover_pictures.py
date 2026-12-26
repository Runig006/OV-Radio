import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path
from unittest import mock

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.modules.module_context import ModuleContext
from ov_radio.services.files.image_saver import ImageSaver
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, make_external_id, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..saving.cover_saver import CoverSaver

MODULE_DIR = Path(__file__).resolve().parents[1]
MUSICBRAINZ_DIR = Path(__file__).resolve().parents[2] / "musicbrainz"
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
FIRST_MBID = "11111111-1111-1111-1111-111111111111"
SECOND_MBID = "22222222-2222-2222-2222-222222222222"
SETTINGS: dict[str, str] = {}
# The saving of a picture is faked, so the bytes only need to be there
PICTURE_BYTES = b"fake picture"


class TestCoverPictures(ModuleTestCase):
    # The cover art site is a fake: the status answered depends on the MusicBrainz id of the album asked
    MODULE_DIR = MODULE_DIR
    KEY_MODULE_DIRS = (MUSICBRAINZ_DIR,)

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.default_status = 200
        self.status_by_mbid: dict[str, int] = {}
        self.saved: list[tuple[int, str]] = []
        artist_id = await create_artist("Artist")
        first_external_id = make_external_id(MUSICBRAINZ_PROVIDER, "release-group", FIRST_MBID)
        second_external_id = make_external_id(MUSICBRAINZ_PROVIDER, "release-group", SECOND_MBID)
        self.first_album_id = await create_album("First", artist_id, [first_external_id])
        self.second_album_id = await create_album("Second", artist_id, [second_external_id])
        self.first_song_id = await create_song("Song of first", artist_id, self.first_album_id)
        self.second_song_id = await create_song("Song of second", artist_id, self.second_album_id)

        def build_http_client(cover_saver: object) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        async def save_image(saver: ImageSaver, service: object, row_id: int, column: str, path: Path) -> None:
            self.saved.append((row_id, column))

        patchers = [
            mock.patch.object(CoverSaver, "build_http_client", build_http_client),
            mock.patch.object(ImageSaver, "save_image", save_image),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for mbid, status in self.status_by_mbid.items():
            if mbid in request.url.path:
                return httpx.Response(status)
        if self.default_status != 200:
            return httpx.Response(self.default_status)
        return httpx.Response(200, content=PICTURE_BYTES)

    async def process(self, song_ids: list[int]) -> dict[int, str]:
        async with session_factory() as session:
            # The songs that failed, by id, with the error
            processed = await self.module.process_songs(song_ids, ModuleContext(session, SETTINGS, {}, None))
            return processed.failed

    async def test_a_failed_cover_fails_only_its_songs(self) -> None:
        self.status_by_mbid = {FIRST_MBID: 500}

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(list(error_by_song_id.keys()), [self.first_song_id])
        self.assertIn("500", error_by_song_id[self.first_song_id])
        self.assertEqual(self.saved, [(self.second_album_id, "cover")])

    async def test_a_site_that_is_down_stops_the_covers(self) -> None:
        self.default_status = 503

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(set(error_by_song_id.keys()), {self.first_song_id, self.second_song_id})
        self.assertEqual(self.saved, [])
        # One request only: the first album found the site down, the other one is not asked
        self.assertEqual(len(self.requests), 1)

    async def test_a_missing_cover_is_not_a_failure(self) -> None:
        self.status_by_mbid = {FIRST_MBID: 404}

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.second_album_id, "cover")])

    async def test_a_blocked_song_is_skipped(self) -> None:
        await save_song_values(self.first_song_id, {"block_meta": True})

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.second_album_id, "cover")])
        for request in self.requests:
            self.assertNotIn(FIRST_MBID, request.url.path)


if __name__ == "__main__":
    unittest.main()
