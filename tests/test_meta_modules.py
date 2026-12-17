import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

import httpx

import ov_radio.models  # noqa: F401
from ov_radio.database import engine, session_factory
from ov_radio.models.base import Base
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

MODULES_DIR = Path(__file__).resolve().parents[1] / "modules"

# The modules are loaded once, the way the app does it
get_module_registry().load_modules(MODULES_DIR)
MUSICBRAINZ = get_module_registry().modules_by_name["musicbrainz"].instance
IMAGES = get_module_registry().modules_by_name["musicbrainz_images"].instance
musicbrainz_client = sys.modules["ov_radio_loaded_modules.musicbrainz.clients.musicbrainz_client"]
RequestPacer = sys.modules["ov_radio_loaded_modules.musicbrainz.clients.request_pacer"].RequestPacer
ImageSaver = sys.modules["ov_radio_loaded_modules.musicbrainz_images.saving.image_saver"].ImageSaver
clue_builder = sys.modules["ov_radio_loaded_modules.musicbrainz.matching.clue_builder"]
SongTagger = sys.modules["ov_radio_loaded_modules.musicbrainz.tagging.song_tagger"].SongTagger
SongMerger = sys.modules["ov_radio_loaded_modules.musicbrainz.tagging.song_merger"].SongMerger
LinksSaver = sys.modules["ov_radio_loaded_modules.wikidata.tagging.links_saver"].LinksSaver

SETTINGS = {
    "contact": "test@example.com",
    "merge_songs": True,
}
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
# The retries of MusicBrainz wait nothing in the tests
NO_RETRY_DELAYS = (0, 0, 0, 0, 0, 0)

# The saving of a picture is faked, so the bytes only need to be there
PICTURE_BYTES = b"fake picture"


async def skip_turn(self: RequestPacer) -> None:
    return None


async def reset_database() -> None:
    await engine.dispose()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)


async def create_artist(name: str) -> int:
    async with session_factory() as session:
        artists = await ArtistService(session).save([{"name": name}])
        return artists[0].id


async def create_album(name: str, artist_id: int, mbid: str) -> int:
    external_id = {
        "provider": MUSICBRAINZ_PROVIDER,
        "external_id": mbid,
        "source": "test",
        "extras": {},
    }
    item = {
        "name": name,
        "artist_ids": [artist_id],
        "external_ids": [external_id],
    }
    async with session_factory() as session:
        albums = await AlbumService(session).save([item])
        return albums[0].id


async def create_song(title: str, artist_id: int, album_id: int | None = None) -> int:
    artist_entry = {
        "artist_id": artist_id,
        "is_primary": True,
    }
    item = {
        "title": title,
        "origin": SongOrigin.UPLOAD,
        "file_status": FileStatus.PLACED,
        "info_status": InfoStatus.PENDING,
        "duration": 200,
        "artists": [artist_entry],
    }
    if album_id is not None:
        album_entry = {
            "album_id": album_id,
            "disc": 1,
            "track": 1,
            "is_primary": True,
        }
        item["albums"] = [album_entry]
    async with session_factory() as session:
        songs = await SongService(session).save([item])
        return songs[0].id


async def create_song_without_artist(title: str, info_hint: dict) -> int:
    item = {
        "title": title,
        "origin": SongOrigin.UPLOAD,
        "file_status": FileStatus.PLACED,
        "info_status": InfoStatus.PENDING,
        "duration": 200,
        "info_hint": info_hint,
    }
    async with session_factory() as session:
        songs = await SongService(session).save([item])
        return songs[0].id


async def create_song_with_recording(title: str, artist_id: int, recording_id: str) -> int:
    external_id = {
        "provider": MUSICBRAINZ_PROVIDER,
        "external_id": recording_id,
        "source": "test",
        "extras": {},
    }
    item = {
        "title": title,
        "origin": SongOrigin.UPLOAD,
        "file_status": FileStatus.PLACED,
        "info_status": InfoStatus.PENDING,
        "duration": 200,
        "artists": [{"artist_id": artist_id, "is_primary": True}],
        "external_ids": [external_id],
    }
    async with session_factory() as session:
        songs = await SongService(session).save([item])
        return songs[0].id


async def set_block_meta(song_id: int, block_meta: bool) -> None:
    async with session_factory() as session:
        await SongService(session).save([{"id": song_id, "block_meta": block_meta}])


async def find_song(song_id: int) -> Song:
    async with session_factory() as session:
        return await session.get(Song, song_id)


class TestMusicbrainzFailures(unittest.IsolatedAsyncioTestCase):
    # The web service of MusicBrainz is a fake: the status answered depends on the title searched

    async def asyncSetUp(self) -> None:
        await reset_database()
        self.requests: list[httpx.Request] = []
        self.default_status = 200
        self.status_by_title: dict[str, int] = {}
        self.artist_id = await create_artist("Artist")

        def build_http_client(contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        patchers = [
            mock.patch.object(RequestPacer, "wait_turn", skip_turn),
            mock.patch.object(musicbrainz_client, "RETRY_DELAYS", NO_RETRY_DELAYS),
            mock.patch.object(MUSICBRAINZ, "build_http_client", build_http_client),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self) -> None:
        await engine.dispose()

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
            return await MUSICBRAINZ.process_songs(song_ids, session, SETTINGS)

    async def test_a_bad_answer_fails_only_its_song(self) -> None:
        bad_id = await create_song("Bad Song", self.artist_id)
        good_id = await create_song("Good Song", self.artist_id)
        self.status_by_title = {"Bad Song": 400}

        error_by_song_id = await self.process([bad_id, good_id])

        self.assertEqual(error_by_song_id, {bad_id: "MusicBrainz answered with status 400"})
        self.assertEqual((await find_song(bad_id)).info_status, InfoStatus.FAILED)
        # The next song is still looked for, and it is not failed
        searched = [request.url.params["query"] for request in self.requests]
        self.assertTrue(any('"Good Song"' in query for query in searched))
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
        items = [
            {"id": unsure_id, "info_status": InfoStatus.UNSURE},
            {"id": tagged_id, "info_status": InfoStatus.TAGGED},
        ]
        async with session_factory() as session:
            await SongService(session).save(items)

        await self.process([unsure_id, tagged_id])

        searched = [request.url.params["query"] for request in self.requests]
        self.assertTrue(any('"Unsure Song"' in query for query in searched))
        self.assertFalse(any('"Tagged Song"' in query for query in searched))

    async def test_a_blocked_song_is_not_searched(self) -> None:
        blocked_id = await create_song("Blocked Song", self.artist_id)
        free_id = await create_song("Free Song", self.artist_id)
        await set_block_meta(blocked_id, True)

        error_by_song_id = await self.process([blocked_id, free_id])

        self.assertNotIn(blocked_id, error_by_song_id)
        searched = [request.url.params["query"] for request in self.requests]
        self.assertFalse(any('"Blocked Song"' in query for query in searched))
        self.assertTrue(any('"Free Song"' in query for query in searched))
        self.assertEqual((await find_song(blocked_id)).info_status, InfoStatus.PENDING)

    async def test_a_song_blocked_before_the_save_is_left_untouched(self) -> None:
        song_id = await create_song("Blocked Later", self.artist_id)
        await set_block_meta(song_id, True)

        async with session_factory() as session:
            await SongTagger(session, "musicbrainz", True).save_doubts({song_id: "Not sure"})
        async with session_factory() as session:
            await SongTagger(session, "musicbrainz", True).save_failures({song_id: "Not found"})

        song = await find_song(song_id)
        self.assertEqual(song.info_status, InfoStatus.PENDING)
        self.assertIsNone(song.module_comments)


class TestImagePictures(unittest.IsolatedAsyncioTestCase):
    # The cover art site is a fake: the status answered depends on the MusicBrainz id of the album asked

    async def asyncSetUp(self) -> None:
        await reset_database()
        self.requests: list[httpx.Request] = []
        self.default_status = 200
        self.status_by_mbid: dict[str, int] = {}
        self.saved: list[tuple[int, str]] = []
        self.artist_id = await create_artist("Artist")
        self.first_mbid = "11111111-1111-1111-1111-111111111111"
        self.second_mbid = "22222222-2222-2222-2222-222222222222"
        self.first_album_id = await create_album("First", self.artist_id, self.first_mbid)
        self.second_album_id = await create_album("Second", self.artist_id, self.second_mbid)
        self.first_song_id = await create_song("Song of first", self.artist_id, self.first_album_id)
        self.second_song_id = await create_song("Song of second", self.artist_id, self.second_album_id)

        def build_http_client(contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        async def save_image(saver: ImageSaver, service: object, row_id: int, column: str, path: Path) -> None:
            self.saved.append((row_id, column))

        patchers = [
            mock.patch.object(IMAGES, "build_http_client", build_http_client),
            mock.patch.object(ImageSaver, "save_image", save_image),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self) -> None:
        await engine.dispose()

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
            return await IMAGES.process_songs(song_ids, session, {"contact": "test@example.com"})

    async def test_a_failed_cover_fails_only_its_songs(self) -> None:
        self.status_by_mbid = {self.first_mbid: 500}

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
        self.status_by_mbid = {self.first_mbid: 404}

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.second_album_id, "cover")])

    async def test_a_blocked_song_is_skipped(self) -> None:
        await set_block_meta(self.first_song_id, True)

        error_by_song_id = await self.process([self.first_song_id, self.second_song_id])

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.saved, [(self.second_album_id, "cover")])
        asked = [request.url.path for request in self.requests]
        self.assertFalse(any(self.first_mbid in path for path in asked))


class TestClueBuilder(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await reset_database()
        self.artist_id = await create_artist("Own Artist")

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def build_clues(self, song_id: int) -> list[tuple[str, list[str]]]:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            clues = clue_builder.build_song_clues(songs[0])
        found = []
        for clue in clues:
            found.append((clue.title, clue.artists))
        return found

    async def test_a_song_with_artists_ignores_what_the_downloader_guessed(self) -> None:
        song_id = await create_song("Real Title", self.artist_id)
        async with session_factory() as session:
            await SongService(session).save([{
                "id": song_id,
                "info_hint": {"title": "Guessed - Title", "artists": ["Guessed Artist"]},
            }])

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Real Title", ["Own Artist"])])

    async def test_a_song_without_artists_uses_the_hint(self) -> None:
        song_id = await create_song_without_artist("Song Without", {
            "title": "Guessed Title",
            "artists": ["Hint Artist"],
        })

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Song Without", ["Hint Artist"]), ("Guessed Title", ["Hint Artist"])])


class TestSongMerger(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await reset_database()
        self.artist_id = await create_artist("Merge Artist")
        self.recording_id = "33333333-3333-3333-3333-333333333333"

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def test_choose_kept_keeps_the_blocked_one(self) -> None:
        older = Song(id=1, created_at=datetime(2020, 1, 1), block_meta=False, file_status=FileStatus.PLACED)
        newer = Song(id=2, created_at=datetime(2021, 1, 1), block_meta=True, file_status=FileStatus.PENDING)
        async with session_factory() as session:
            merger = SongMerger(session, "musicbrainz")
            kept, removed = merger.choose_kept(older, newer)
        self.assertIs(kept, newer)
        self.assertIs(removed, older)

    async def test_two_blocked_songs_are_not_merged(self) -> None:
        holder_id = await create_song_with_recording("Holder", self.artist_id, self.recording_id)
        song_id = await create_song("Blocked Copy", self.artist_id)
        await set_block_meta(holder_id, True)
        await set_block_meta(song_id, True)

        async with session_factory() as session:
            await SongMerger(session, "musicbrainz").merge_song(song_id, self.recording_id)

        song = await find_song(song_id)
        self.assertIsNone(song.module_comments)
        self.assertIsNone(song.deleted_at)
        holder = await find_song(holder_id)
        self.assertIsNone(holder.deleted_at)
        self.assertIsNone(holder.module_comments)


class TestWikidataGenres(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await reset_database()
        self.artist_id = await create_artist("Genre Artist")

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def genre_count(self, song_id: int) -> int:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return len(songs[0].genre_songs)

    async def test_a_blocked_song_gets_no_genres(self) -> None:
        blocked_id = await create_song("Blocked Genre", self.artist_id)
        free_id = await create_song("Free Genre", self.artist_id)
        await set_block_meta(blocked_id, True)

        async with session_factory() as session:
            await LinksSaver(session, "wikidata").save_genres({blocked_id: ["Rock"], free_id: ["Rock"]})

        self.assertEqual(await self.genre_count(blocked_id), 0)
        self.assertEqual(await self.genre_count(free_id), 1)


if __name__ == "__main__":
    unittest.main()
