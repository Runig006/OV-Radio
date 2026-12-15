import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest import mock

# Everything lives in a temporary folder: database and storage. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

import httpx  # noqa: E402
from cashews import cache  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

import ov_radio.modules.metadata.get_metadata_modules as metadata_lookup  # noqa: E402
from ov_radio.app_settings import get_app_settings  # noqa: E402
from ov_radio.clients import base, musicbrainz  # noqa: E402
from ov_radio.clients.base import SERVICE_INTERVALS, ServiceError, Throttle  # noqa: E402
from ov_radio.controllers.resources import SongResource, present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.files import AudioFile  # noqa: E402
from ov_radio.entities.inputs import SongTagInput  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.ingest import song_checker  # noqa: E402
from ov_radio.ingest.song_checker import SongChecker  # noqa: E402
from ov_radio.models import Artist, ArtistSong, Song, SongStatus  # noqa: E402
from ov_radio.modules import Modules, ModuleKind  # noqa: E402
from ov_radio.modules.metadata import ModuleUnavailable  # noqa: E402
from ov_radio.repositories import SongRepository  # noqa: E402
from ov_radio.workers import tag_worker  # noqa: E402
from ov_radio.workers.tag_worker import IDENTIFICATION_RETRY_MINUTES, TagWorker  # noqa: E402

SONG_RECORDING = "11111111-1111-1111-1111-111111111111"
OTHER_RECORDING = "22222222-2222-2222-2222-222222222222"
ARTIST_ID = "33333333-3333-3333-3333-333333333333"
GROUP_ID = "44444444-4444-4444-4444-444444444444"
COMPILATION_GROUP_ID = "55555555-5555-5555-5555-555555555555"
DIGITAL_RELEASE = "66666666-6666-6666-6666-666666666666"
CD_RELEASE = "77777777-7777-7777-7777-777777777777"
COMPILATION_RELEASE = "88888888-8888-8888-8888-888888888888"
ACOUSTID_KEY_SETTING = "modules.acoustid.key"
FILE_DURATION = 200.0
SEARCH_QUERY = 'recording:"Song" AND artist:"Band"'


def instant_throttles() -> dict[str, Throttle]:
    # A throttle that never waits for each service
    throttles: dict[str, Throttle] = {}
    for service in SERVICE_INTERVALS:
        throttles[service] = Throttle(0)
    return throttles


def make_release(
    release_id: str, group_id: str, media_format: str, group_type: str = "Album", secondary: list[str] | None = None,
) -> dict:
    # A release in the shape of a MusicBrainz search result: its group, its medium and its credit
    group: dict = {
        "id": group_id,
        "primary-type": group_type,
        "secondary-types": secondary or [],
    }
    medium: dict = {
        "format": media_format,
        "position": 1,
        "track-count": 10,
        "track-offset": 2,
    }
    credit: dict = {
        "artist": {
            "id": ARTIST_ID,
            "name": "Band",
        },
    }
    return {
        "id": release_id,
        "title": "Album " + release_id[:1],
        "status": "Official",
        "date": "2020-05-01",
        "release-group": group,
        "media": [medium],
        "artist-credit": [credit],
    }


def make_recording(recording_id: str, releases: list[dict], length: int | None = 200000) -> dict:
    # A recording in the shape of a MusicBrainz search result
    credit: dict = {
        "artist": {
            "id": ARTIST_ID,
            "name": "Band",
        },
    }
    recording: dict = {
        "id": recording_id,
        "title": "Song",
        "disambiguation": "",
        "first-release-date": "2020-05-01",
        "artist-credit": [credit],
        "releases": releases,
    }
    if length is not None:
        recording["length"] = length
    return recording


def make_album_recording(recording_id: str) -> dict:
    # On two editions of one album: the best case for the choice of a release
    releases: list[dict] = [
        make_release(CD_RELEASE, GROUP_ID, "CD"),
        make_release(DIGITAL_RELEASE, GROUP_ID, "Digital Media"),
    ]
    return make_recording(recording_id, releases)


def make_compilation_recording(recording_id: str) -> dict:
    # Known only on a compilation: a doubtful choice
    release: dict = make_release(COMPILATION_RELEASE, COMPILATION_GROUP_ID, "CD", "Album", ["Compilation"])
    return make_recording(recording_id, [release])


def make_acoustid_result(score: float, recording_id: str, title: str = "Song", duration: int = 200) -> dict:
    artist: dict = {
        "id": ARTIST_ID,
        "name": "Band",
    }
    recording: dict = {
        "id": recording_id,
        "title": title,
        "duration": duration,
        "artists": [artist],
    }
    return {
        "score": score,
        "recordings": [recording],
    }


class SwitchesFake:
    # Stands for the AppSettings that start_modules reads: the switches only
    def __init__(self, values: dict[str, bool]) -> None:
        self.values: dict[str, bool] = values

    def get(self, key: str) -> Any:
        return self.values[key]


class FakeServices:
    # What AcoustID and MusicBrainz answer; every other request is a 500, so a real call shows up as a failure
    def __init__(self) -> None:
        self.acoustid_results: list[dict] = []
        self.acoustid_response: httpx.Response | None = None
        # By recording id, what the id lookup finds
        self.recordings: dict[str, dict] = {}
        # What every search by artist and title finds
        self.search_results: list[dict] = []
        # By entity id, the genres of a release group or an artist
        self.genres: dict[str, list[dict]] = {}
        self.fingerprints: list[str] = []
        self.id_lookups: list[str] = []
        self.searches: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        host: str = request.url.host
        if host == "api.acoustid.org":
            return self.handle_acoustid(request)
        if host == "musicbrainz.org":
            return self.handle_musicbrainz(request)
        return httpx.Response(500, text="unexpected request to " + str(request.url))

    def handle_acoustid(self, request: httpx.Request) -> httpx.Response:
        self.fingerprints.append(request.content.decode())
        if self.acoustid_response is not None:
            return self.acoustid_response
        body: dict = {
            "status": "ok",
            "results": self.acoustid_results,
        }
        return httpx.Response(200, json=body)

    def handle_musicbrainz(self, request: httpx.Request) -> httpx.Response:
        path: str = request.url.path
        if path.endswith("/recording"):
            query: str = request.url.params["query"]
            if query.startswith("rid:"):
                self.id_lookups.append(query)
                found: list[dict] = []
                for part in query.split(" OR "):
                    recording_id: str = part.removeprefix("rid:")
                    if recording_id in self.recordings:
                        found.append(self.recordings[recording_id])
                return httpx.Response(200, json={"recordings": found})
            self.searches.append(query)
            return httpx.Response(200, json={"recordings": self.search_results})
        entity_id: str = path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"genres": self.genres.get(entity_id, [])})


class SongCheckerCase(unittest.IsolatedAsyncioTestCase):
    # The fake services and the real metadata modules the tests of the checker and of the tag worker share
    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(os.environ["DATABASE_URL"])
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.drop_all)
            await connection.run_sync(SQLModel.metadata.create_all)
        self.services = FakeServices()
        self.audio: AudioFile = AudioFile(
            duration=FILE_DURATION,
            size=1000,
            bit_rate=128,
            sampling_rate=44100,
            channel_count=2,
            tags={},
            fingerprint="FINGERPRINT",
        )
        throttle = mock.patch.dict(base.SERVICE_THROTTLES, instant_throttles())
        throttle.start()
        self.addCleanup(throttle.stop)
        cache.setup("mem://")
        await cache.clear()
        await self.install_services()

    async def install_services(self) -> None:
        # The real metadata modules, started, with their HTTP cut over to the fake services and the key of AcoustID set
        transport = httpx.MockTransport(self.services.handle)
        switches: dict[str, bool] = {}
        for loaded in Modules().get_loaded_modules():
            switches["modules.{}.enabled".format(loaded.name)] = loaded.kind == ModuleKind.METADATA
        self.modules = Modules()
        await self.modules.start_modules(SwitchesFake(switches))
        self.addAsyncCleanup(self.modules.stop_modules)
        for module in self.modules.get_modules_of_kind(ModuleKind.METADATA):
            await module.client.http.aclose()
            if module.NAME == "musicbrainz":
                module.client.http = httpx.AsyncClient(base_url=musicbrainz.URL, transport=transport)
            else:
                module.client.http = httpx.AsyncClient(transport=transport)
        await get_app_settings().replace({ACOUSTID_KEY_SETTING: "test"})
        self.addAsyncCleanup(get_app_settings().replace, {ACOUSTID_KEY_SETTING: ""})
        for patcher in (
            mock.patch.object(metadata_lookup, "get_modules", return_value=self.modules),
            mock.patch.object(song_checker, "read_audio", lambda path: self.audio),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    async def add_song(self, title: str = "Song", artist_name: str = "Band") -> Song:
        # A downloaded song waiting for its tags, credited to one artist
        async with self.session() as session:
            artist = Artist(name=artist_name)
            song = Song(title=title, status=SongStatus.TAG_PENDING, file="song.mp3")
            session.add_all([artist, song])
            await session.flush()
            session.add(ArtistSong(song_id=song.id, artist_id=artist.id, sort=0))
            await session.commit()
            return song

    async def check_song(self, song: Song) -> tuple[SongTagInput, SongChecker]:
        # The request the checker makes for the only song
        async with self.session() as session:
            checker = SongChecker(session)
            requests: list[SongTagInput] = await checker.check([song])
        self.assertEqual(len(requests), 1)
        return requests[0], checker

    def assert_unidentified(self, request: SongTagInput) -> None:
        # Only what the file and its tags say: no id of MusicBrainz, no album
        self.assertIsNone(request.musicbrainz_id)
        self.assertIsNone(request.album)
        self.assertEqual(request.title, "Song")


class SongCheckerTest(SongCheckerCase):
    async def test_a_fingerprint_that_passes_gives_the_album_edition_and_its_genres(self) -> None:
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING)]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        self.services.genres = {
            GROUP_ID: [
                {"name": "rock", "count": 5},
                {"name": "disco", "count": 2},
                {"name": "unvoted", "count": 0},
            ],
        }
        song: Song = await self.add_song()
        request, checker = await self.check_song(song)
        self.assertEqual(request.musicbrainz_id, SONG_RECORDING)
        self.assertEqual(request.title, "Song")
        self.assertEqual(request.year, 2020)
        self.assertEqual(request.disc, 1)
        self.assertEqual(request.track, 3)
        # Digital Media comes before CD in the preferred formats
        self.assertEqual(request.album.musicbrainz_id, DIGITAL_RELEASE)
        self.assertEqual(request.album.artist.musicbrainz_id, ARTIST_ID)
        self.assertEqual(request.artists[0].musicbrainz_id, ARTIST_ID)
        genre_names: list[str] = []
        for genre in request.genres:
            genre_names.append(genre.name)
        self.assertEqual(genre_names, ["Rock", "Disco"])
        self.assertEqual(checker.placements[song.id].group_id, GROUP_ID)
        self.assertEqual(self.services.id_lookups, ["rid:" + SONG_RECORDING])
        self.assertEqual(self.services.searches, [])
        self.assertIn("fingerprint=FINGERPRINT", self.services.fingerprints[0])

    async def test_a_match_under_the_threshold_is_not_taken(self) -> None:
        self.services.acoustid_results = [make_acoustid_result(0.5, SONG_RECORDING)]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        request, checker = await self.check_song(await self.add_song())
        self.assert_unidentified(request)
        self.assertEqual(checker.placements, {})
        # Nothing to look up by id: it went straight to the search by text, which found nothing
        self.assertEqual(self.services.id_lookups, [])
        self.assertEqual(self.services.searches, [SEARCH_QUERY])

    async def test_a_recording_of_another_length_is_not_taken(self) -> None:
        # 7 seconds is the most it may differ from the file
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING, duration=int(FILE_DURATION) + 8)]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        request, _ = await self.check_song(await self.add_song())
        self.assert_unidentified(request)
        self.assertEqual(self.services.id_lookups, [])

    async def test_a_recording_in_the_tolerance_of_length_is_taken(self) -> None:
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING, duration=int(FILE_DURATION) + 7)]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        request, _ = await self.check_song(await self.add_song())
        self.assertEqual(request.musicbrainz_id, SONG_RECORDING)

    async def test_a_recording_with_another_title_is_not_taken(self) -> None:
        # A fingerprint is sometimes linked to the wrong song: less than half of its words are in the tags
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING, title="Completely Different")]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        request, _ = await self.check_song(await self.add_song())
        self.assert_unidentified(request)
        self.assertEqual(self.services.id_lookups, [])

    async def test_a_song_without_a_fingerprint_is_searched_by_artist_and_title(self) -> None:
        self.audio.fingerprint = ""
        self.services.search_results = [make_album_recording(OTHER_RECORDING)]
        request, checker = await self.check_song(await self.add_song())
        self.assertEqual(request.musicbrainz_id, OTHER_RECORDING)
        self.assertEqual(request.album.musicbrainz_id, DIGITAL_RELEASE)
        self.assertEqual(self.services.fingerprints, [])
        self.assertEqual(self.services.searches, [SEARCH_QUERY])
        self.assertEqual(len(checker.placements), 1)

    async def test_the_search_by_text_leaves_out_special_versions_and_other_lengths(self) -> None:
        self.audio.fingerprint = ""
        live: dict = make_album_recording(SONG_RECORDING)
        live["disambiguation"] = "live"
        long_one: dict = make_album_recording(OTHER_RECORDING)
        # 45 seconds is the most it may differ from the file
        long_one["length"] = int((FILE_DURATION + 46) * 1000)
        self.services.search_results = [live, long_one]
        request, _ = await self.check_song(await self.add_song())
        self.assert_unidentified(request)

    async def test_a_doubtful_choice_searches_again_and_takes_the_best_release_of_all(self) -> None:
        # The fingerprint is linked only to a recording on a compilation: the same song by text is on an album
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING)]
        self.services.recordings = {SONG_RECORDING: make_compilation_recording(SONG_RECORDING)}
        self.services.search_results = [make_album_recording(OTHER_RECORDING)]
        request, _ = await self.check_song(await self.add_song())
        self.assertEqual(request.musicbrainz_id, OTHER_RECORDING)
        self.assertEqual(request.album.musicbrainz_id, DIGITAL_RELEASE)
        self.assertEqual(self.services.searches, [SEARCH_QUERY])

    async def test_a_recording_alone_on_a_compilation_stays_when_the_search_finds_nothing_better(self) -> None:
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING)]
        self.services.recordings = {SONG_RECORDING: make_compilation_recording(SONG_RECORDING)}
        song: Song = await self.add_song()
        request, checker = await self.check_song(song)
        self.assertEqual(request.musicbrainz_id, SONG_RECORDING)
        self.assertEqual(request.album.musicbrainz_id, COMPILATION_RELEASE)
        self.assertEqual(len(self.services.searches), 1)
        self.assertEqual(checker.placements[song.id].rank[0], 5)

    async def test_a_recording_musicbrainz_does_not_know_gives_a_song_without_its_id(self) -> None:
        # AcoustID has the recording, the index of MusicBrainz does not: the text search is the only way left
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING)]
        request, checker = await self.check_song(await self.add_song())
        self.assert_unidentified(request)
        # The song keeps the artists it had
        self.assertIsNone(request.artists)
        self.assertEqual(self.services.id_lookups, ["rid:" + SONG_RECORDING])
        self.assertEqual(len(self.services.searches), 1)
        self.assertEqual(checker.placements, {})

    async def test_an_error_of_acoustid_fails_the_whole_batch(self) -> None:
        error_body: dict = {
            "status": "error",
            "error": {"code": 4},
        }
        self.services.acoustid_response = httpx.Response(400, json=error_body)
        song: Song = await self.add_song()
        async with self.session() as session:
            with self.assertRaisesRegex(ServiceError, "acoustid 400"):
                await SongChecker(session).check([song])
        self.assertEqual(self.services.id_lookups, [])


class TagHintTest(SongCheckerCase):
    # What the tag worker does with a batch that a module cannot identify now: the songs wait, they are not failed

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.place_worker = mock.Mock()
        self.worker = TagWorker(self.engine, EventHub(present_event), self.place_worker)
        self.addAsyncCleanup(self.worker.stop)
        # The covers have their own tests: here the batch ends at the save
        finder = mock.AsyncMock(return_value={})
        patcher = mock.patch.object(tag_worker.CoverArtDownloader, "find", finder)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def run_batch(self, song: Song) -> None:
        async with self.session() as session:
            await self.worker.handle(session, [song.id])

    async def reload(self, song: Song) -> Song:
        async with self.session() as session:
            found: Song | None = await SongRepository(session).find_with_relations(song.id)
        self.assertIsNotNone(found)
        return found

    async def wait_until(self, song: Song, retry_at: datetime | None) -> None:
        # A song that a module could not identify before
        async with self.session() as session:
            stored: Song = await SongRepository(session).find(song.id)
            stored.set_tag_hint("acoustid", "acoustid 400: before", retry_at)
            await session.commit()

    @staticmethod
    def naive(value: datetime) -> datetime:
        return value.replace(tzinfo=None)

    async def test_a_service_that_is_down_keeps_the_song_pending_with_a_hint_and_a_retry(self) -> None:
        error_body: dict = {
            "status": "error",
            "error": {"code": 4},
        }
        self.services.acoustid_response = httpx.Response(400, json=error_body)
        song: Song = await self.add_song()
        before: datetime = datetime.now(UTC)
        await self.run_batch(song)
        after: datetime = datetime.now(UTC)
        waiting: Song = await self.reload(song)
        self.assertEqual(waiting.status, SongStatus.TAG_PENDING)
        self.assertEqual(waiting.tag_hint_module, "acoustid")
        self.assertIn("acoustid 400", waiting.tag_hint)
        self.assertIsNone(waiting.failure)
        minutes: timedelta = timedelta(minutes=IDENTIFICATION_RETRY_MINUTES)
        self.assertGreaterEqual(self.naive(waiting.tag_retry_at), self.naive(before + minutes))
        self.assertLessEqual(self.naive(waiting.tag_retry_at), self.naive(after + minutes))
        # The API shows it, and the worker sleeps until then
        resource: SongResource = SongResource.from_song(waiting)
        self.assertEqual(resource.tag_hint_module, "acoustid")
        self.assertEqual(resource.tag_hint, waiting.tag_hint)
        self.assertEqual(resource.tag_retry_at, waiting.tag_retry_at)
        self.assertIsNotNone(self.worker.timer)
        self.assertEqual(self.worker.queued, set())

    async def test_the_time_a_service_gives_is_the_retry_time(self) -> None:
        back: datetime = datetime.now(UTC) + timedelta(hours=5)
        unavailable = ModuleUnavailable("rate limited", retry_after=back, module="musicbrainz")
        patcher = mock.patch.object(SongChecker, "check", mock.AsyncMock(side_effect=unavailable))
        patcher.start()
        self.addCleanup(patcher.stop)
        song: Song = await self.add_song()
        await self.run_batch(song)
        waiting: Song = await self.reload(song)
        self.assertEqual(waiting.status, SongStatus.TAG_PENDING)
        self.assertEqual(waiting.tag_hint_module, "musicbrainz")
        self.assertEqual(waiting.tag_hint, "rate limited")
        self.assertEqual(self.naive(waiting.tag_retry_at), self.naive(back))

    async def test_a_song_with_a_retry_in_the_future_is_not_taken(self) -> None:
        song: Song = await self.add_song()
        await self.wait_until(song, datetime.now(UTC) + timedelta(hours=1))
        await self.run_batch(song)
        self.assertEqual(self.services.fingerprints, [])
        waiting: Song = await self.reload(song)
        self.assertEqual(waiting.status, SongStatus.TAG_PENDING)
        self.assertEqual(waiting.tag_hint, "acoustid 400: before")
        async with self.session() as session:
            self.assertEqual(await self.worker.pending_ids(session), [])
        # It comes back through the timer, not through the queue
        await self.worker.schedule()
        self.assertEqual(self.worker.queued, set())
        self.assertIsNotNone(self.worker.timer)

    async def test_a_song_with_a_retry_in_the_past_is_taken_and_its_hint_is_cleared_on_success(self) -> None:
        self.services.acoustid_results = [make_acoustid_result(0.95, SONG_RECORDING)]
        self.services.recordings = {SONG_RECORDING: make_album_recording(SONG_RECORDING)}
        song: Song = await self.add_song()
        await self.wait_until(song, datetime.now(UTC) - timedelta(minutes=1))
        async with self.session() as session:
            self.assertEqual(await self.worker.pending_ids(session), [song.id])
        # The timer wakes the worker: the song is queued
        await self.worker.schedule()
        self.assertEqual(self.worker.queued, {song.id})
        await self.run_batch(song)
        saved: Song = await self.reload(song)
        self.assertEqual(saved.musicbrainz_id, SONG_RECORDING)
        self.assertNotEqual(saved.status, SongStatus.TAG_PENDING)
        self.assertNotEqual(saved.status, SongStatus.TAG_FAILED)
        self.assertIsNone(saved.tag_hint_module)
        self.assertIsNone(saved.tag_hint)
        self.assertIsNone(saved.tag_retry_at)

    async def test_without_an_identification_module_the_song_waits_with_a_hint_and_no_retry(self) -> None:
        patcher = mock.patch.object(song_checker, "get_metadata_modules", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        song: Song = await self.add_song()
        await self.run_batch(song)
        waiting: Song = await self.reload(song)
        self.assertEqual(waiting.status, SongStatus.TAG_PENDING)
        self.assertIsNone(waiting.tag_hint_module)
        self.assertEqual(waiting.tag_hint, "no identification module running")
        self.assertIsNone(waiting.tag_retry_at)
        self.assertEqual(self.services.fingerprints, [])
        self.assertIsNone(self.worker.timer)

    async def test_an_error_that_is_not_the_fault_of_a_module_still_fails_the_song(self) -> None:
        patcher = mock.patch.object(SongChecker, "check", mock.AsyncMock(side_effect=ValueError("broken file")))
        patcher.start()
        self.addCleanup(patcher.stop)
        song: Song = await self.add_song()
        await self.worker._handle_batch([song.id])
        failed: Song = await self.reload(song)
        self.assertEqual(failed.status, SongStatus.TAG_FAILED)
        self.assertEqual(failed.failure.reason, "error")
        self.assertEqual(failed.failure.message, "broken file")
        self.assertIsNone(failed.tag_hint)
        self.assertIsNone(failed.tag_retry_at)


if __name__ == "__main__":
    unittest.main()
