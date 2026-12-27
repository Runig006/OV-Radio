import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import hashlib
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import ov_radio.models  # noqa: F401  (imports every model so the metadata is complete)
from ov_radio.database.base import Base
from ov_radio.database.change_queue import ChangeQueue
from ov_radio.database.change_tracker import TrackedSession
from ov_radio.database.sessions import enable_sqlite_foreign_keys
from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre import Genre
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.staging_files_backend import StagingFilesBackend
from ov_radio.services.files.file_service import FileService
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.workers.system.file_placement_worker import FilePlacementWorker
from tests.fake_opus_tags import TAGS_MARK, FakeOpusTags

WORKER_LOGGER = "ov_radio.workers.system.file_placement_worker"
CONTENT = b"0123456789" * 100

# The bytes of a staged picture: the worker names it by their sha1, it never reads it as a picture
PICTURE = b"RIFF picture" * 10
PICTURE_NAME = hashlib.sha1(PICTURE).hexdigest() + ".webp"

# CONTENT is no audio: its duration is faked, except in the test of a real file
FAKE_DURATION = 215
REAL_SECONDS = 3

# Seconds a lock test may wait before it fails instead of hanging, and how long it lets a blocked save try
LOCK_TIMEOUT = 20
BLOCKED_WAIT = 0.5

async def list_keys(backend: LocalBackend | StagingFilesBackend, prefix: str) -> list[str]:
    # Keys listed under prefix
    keys: list[str] = []
    async for key in backend.iter_files(prefix):
        keys.append(key)
    return keys


class TestRefValidation(unittest.TestCase):
    # Models accept only full refs of known storages

    def test_song_file_unknown_storage(self) -> None:
        song = Song()
        with self.assertRaises(ValueError):
            song.file = "nope://x.opus"

    def test_song_file_missing_separator(self) -> None:
        song = Song()
        with self.assertRaises(ValueError):
            song.file = "x.opus"

    def test_known_storages_and_none(self) -> None:
        song = Song()
        song.file = "temp://x.opus"
        song.cover = "local://a/b.webp"
        self.assertEqual(song.file, "temp://x.opus")
        self.assertEqual(song.cover, "local://a/b.webp")
        song.file = None
        self.assertIsNone(song.file)

    def test_album_cover_and_artist_image(self) -> None:
        album = Album()
        artist = Artist()
        with self.assertRaises(ValueError):
            album.cover = "nope://c.webp"
        with self.assertRaises(ValueError):
            artist.image = "nope://i.webp"
        album.cover = "local://c.webp"
        artist.image = "local://i.webp"
        artist.name = "Still searchable"
        self.assertEqual(artist.name_searchable, "still searchable")


class TestFilePlacementWorker(unittest.IsolatedAsyncioTestCase):
    # Worker over a SQLite file, a local storage and a staging storage in a temporary folder.
    # The tracker pushes into get_change_queue(): it is patched here to return a queue of the test.

    async def asyncSetUp(self) -> None:
        # Temporary folder, removed after the engine is disposed
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.root = root
        self.work_dir = root / "work"
        self.work_dir.mkdir()

        # Database with foreign keys on and the whole schema; the busy timeout is the time a writer waits for the lock
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{(root / 'test.sqlite3').as_posix()}",
            connect_args={"timeout": 30},
        )
        event.listen(self.engine.sync_engine, "connect", enable_sqlite_foreign_keys)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        # Storages and file service
        self.local = LocalBackend(root / "catalog", self.work_dir)
        self.staging = StagingFilesBackend(
            LocalBackend(root / "temp", self.work_dir),
            "temp",
            1024 * 1024,
            frozenset({".opus", ".webp"}),
        )
        self.service = FileService({"local": self.local, "temp": self.staging}, self.work_dir)

        # Tracked sessions produce changes, the worker uses plain ones
        self.tracked = async_sessionmaker(self.engine, expire_on_commit=False, sync_session_class=TrackedSession)
        self.plain = async_sessionmaker(self.engine, expire_on_commit=False)

        # Queue of this test instead of the process-wide one
        self.queue = ChangeQueue()
        patcher = mock.patch("ov_radio.database.change_tracker.get_change_queue", return_value=self.queue)
        patcher.start()
        self.addCleanup(patcher.stop)

        # The fake tags leave the content alone here, the tests of the tags use their own worker
        self.fake_tags = FakeOpusTags(mark=False)
        self.duration_patcher = mock.patch.object(FileService, "read_duration", return_value=FAKE_DURATION)
        self.duration_patcher.start()
        self.addCleanup(self.duration_patcher.stop)
        self.service.tags = self.fake_tags
        self.worker = FilePlacementWorker(self.plain, self.service, "local", self.queue)

    async def asyncTearDown(self) -> None:
        # The database file must be free before the folder goes away
        await self.engine.dispose()

    async def stage_file(self, name: str, content: bytes) -> str:
        # Work file staged in temp, returns its ref
        work_file = self.work_dir / name
        work_file.write_bytes(content)
        return await self.staging.stage(work_file)

    async def create_artist(self, name: str) -> int:
        # Artist through a tracked session
        async with self.tracked() as session:
            artist = Artist(name=name)
            session.add(artist)
            await session.commit()
            return artist.id

    async def create_album(self, name: str, artist_id: int) -> int:
        # Album through a tracked session
        async with self.tracked() as session:
            album = Album(name=name)
            session.add(album)
            await session.flush()
            session.add(AlbumArtist(album_id=album.id, artist_id=artist_id, sort=0))
            await session.commit()
            return album.id

    async def create_genre(self, name: str) -> int:
        # Genre through a tracked session
        async with self.tracked() as session:
            genre = Genre(name=name)
            session.add(genre)
            await session.commit()
            return genre.id

    async def create_song(
        self,
        title: str,
        file: str | None,
        status: FileStatus,
        album_id: int | None,
        artist_id: int | None,
        track: int = 1,
    ) -> int:
        # Song and its primary links through a tracked session
        async with self.tracked() as session:
            song = Song(title=title, file=file, file_status=int(status), info_status=1, origin=1)
            session.add(song)
            await session.flush()
            if album_id is not None:
                session.add(AlbumSong(song_id=song.id, album_id=album_id, disc=1, track=track, is_primary=True))
            if artist_id is not None:
                session.add(ArtistSong(song_id=song.id, artist_id=artist_id, sort=0, is_primary=True))
            await session.commit()
            return song.id

    async def load_song(self, song_id: int) -> Song:
        # Song as stored, read through a plain session
        async with self.plain() as session:
            song = await session.get(Song, song_id)
            self.assertIsNotNone(song)
            return song

    async def create_placed_song(self, title: str = "Song") -> tuple[int, str]:
        # Song placed by the worker in the catalog, returns its id and its placed ref; the queue is left empty
        ref = await self.stage_file(f"{title}.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song(title, ref, FileStatus.PENDING, album_id, artist_id)
        await self.worker.process(self.queue.drain())
        song = await self.load_song(song_id)
        self.queue.drain()
        self.queue.drain_trash()
        return song_id, song.file

    async def start_paused_worker(self, changes: set[tuple[str, int]]) -> tuple[asyncio.Task, asyncio.Event]:
        # Worker whose transfer stops half way, inside the locked transaction; returns its task and the release event
        entered = asyncio.Event()
        release = asyncio.Event()
        original_transfer = self.service.transfer

        async def paused_transfer(source_ref: str, target_ref: str) -> None:
            entered.set()
            await release.wait()
            await original_transfer(source_ref, target_ref)

        patcher = mock.patch.object(self.service, "transfer", side_effect=paused_transfer)
        patcher.start()
        self.addCleanup(patcher.stop)

        task = asyncio.create_task(self.worker.process(changes))
        await asyncio.wait_for(entered.wait(), LOCK_TIMEOUT)
        return task, release

    async def save_song(self, item: dict) -> None:
        # API save through a tracked session
        async with self.tracked() as session:
            await SongService(session).save([item])

    async def delete_song(self, song_id: int) -> None:
        # API delete through a tracked session
        async with self.tracked() as session:
            await SongService(session).delete([song_id], trash=True)

    async def finish_blocked_api(self, worker_task: asyncio.Task, release: asyncio.Event, api_task: asyncio.Task) -> None:
        # The API call must still wait while the worker holds the lock; then both finish in time
        await asyncio.sleep(BLOCKED_WAIT)
        self.assertFalse(api_task.done())
        release.set()
        await asyncio.wait_for(asyncio.gather(worker_task, api_task), LOCK_TIMEOUT)

    async def test_a_song_saved_with_a_json_info_hint_is_placed_and_keeps_it(self) -> None:
        # What the song intake saves: born pending, its file in temp, what the source knew as JSON
        ref = await self.stage_file("hinted.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        info = {
            "title": "Hinted",
            "raw": "Artist - Hinted (Official Video)",
            "duration": 215,
        }
        item = {
            "title": "Hinted",
            "file": ref,
            "file_status": int(FileStatus.PENDING),
            "info_status": 1,
            "info_hint": info,
            "origin": 2,
        }
        async with self.tracked() as session:
            song_id = (await SongService(session).save([item]))[0].id
            session.add(AlbumSong(song_id=song_id, album_id=album_id, disc=1, track=1, is_primary=True))
            session.add(ArtistSong(song_id=song_id, artist_id=artist_id, sort=0, is_primary=True))
            await session.commit()
        await self.worker.process(self.queue.drain())

        song = await self.load_song(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertTrue(song.file.startswith("local://"))
        self.assertEqual(song.info_hint, info)

    async def test_pending_song_is_placed(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)

        await self.worker.process(self.queue.drain())

        key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        song = await self.load_song(song_id)
        self.assertEqual(song.file, f"local://{key}")
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.md5, hashlib.md5(CONTENT).hexdigest())
        self.assertEqual(song.size, len(CONTENT))
        self.assertEqual(song.duration, FAKE_DURATION)
        self.assertTrue(await self.local.exists(key))
        self.assertEqual(await list_keys(self.staging, ""), [])

    @unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
    async def test_the_duration_is_measured_from_the_placed_file(self) -> None:
        # A real Opus file of 3 seconds: the song had another duration, the file says how long it is
        self.duration_patcher.stop()
        audio = make_audio(self.work_dir / "real.opus", ["-c:a", "libopus"], REAL_SECONDS)
        ref = await self.staging.stage(audio)
        artist_id = await self.create_artist("Artist")
        song_id = await self.create_song("Real", ref, FileStatus.PENDING, None, artist_id)
        async with self.tracked() as session:
            song = await session.get(Song, song_id)
            song.duration = FAKE_DURATION
            await session.commit()

        await self.worker.process(self.queue.drain())

        song = await self.load_song(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertAlmostEqual(song.duration, REAL_SECONDS, delta=0.05)

    @unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
    async def test_the_duration_of_a_real_file_is_read_to_the_millisecond(self) -> None:
        # A real WAV of 1.234 seconds: no encoder delay, so FFmpeg gives its length to the millisecond
        self.duration_patcher.stop()
        audio = make_audio(self.work_dir / "fraction.wav", ["-c:a", "pcm_s16le"], 1.234)

        self.assertEqual(self.service.read_duration(audio), 1.234)

    async def test_artist_rename_moves_file(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        await self.worker.process(self.queue.drain())
        old_key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        old_song = await self.load_song(song_id)

        async with self.tracked() as session:
            artist = await session.get(Artist, artist_id)
            artist.name = "Renamed"
            await session.commit()
        await self.worker.process(self.queue.drain())

        new_key = "Renamed (1)/Album (1)/music/files/01 - Song (1).opus"
        song = await self.load_song(song_id)
        self.assertEqual(song.file, f"local://{new_key}")
        self.assertEqual(song.md5, old_song.md5)
        self.assertTrue(await self.local.exists(new_key))
        self.assertFalse(await self.local.exists(old_key))

    async def test_album_artist_rename_moves_album_songs(self) -> None:
        # Songs credit another artist: the album folder hangs from the album artist
        album_artist_id = await self.create_artist("Album Artist")
        song_artist_id = await self.create_artist("Song Artist")
        album_id = await self.create_album("Album", album_artist_id)
        song_ids: list[int] = []
        for track in [1, 2]:
            ref = await self.stage_file(f"{track}.tmp.opus", CONTENT + bytes([track]))
            song_ids.append(await self.create_song(f"Song {track}", ref, FileStatus.PENDING, album_id, song_artist_id, track))
        await self.worker.process(self.queue.drain())

        async with self.tracked() as session:
            artist = await session.get(Artist, album_artist_id)
            artist.name = "Renamed"
            await session.commit()
        await self.worker.process(self.queue.drain())

        for track, song_id in enumerate(song_ids, start=1):
            key = f"Renamed (1)/Album (1)/music/files/0{track} - Song {track} ({song_id}).opus"
            song = await self.load_song(song_id)
            self.assertEqual(song.file, f"local://{key}")
            self.assertTrue(await self.local.exists(key))
        self.assertEqual(await list_keys(self.local, "Album Artist (1)"), [])

    async def test_commit_failure_moves_file_back(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        changes = self.queue.drain()

        with mock.patch.object(AsyncSession, "commit", side_effect=RuntimeError("boom")):
            with self.assertLogs(WORKER_LOGGER, level=logging.ERROR):
                await self.worker.process(changes)

        song = await self.load_song(song_id)
        self.assertEqual(song.file, ref)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertIsNone(song.md5)
        self.assertTrue(await self.service.exists(ref))
        self.assertEqual(await list_keys(self.local, ""), [])

    async def test_song_without_primary_goes_to_unknown(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        song_id = await self.create_song("Lonely", ref, FileStatus.PENDING, None, None)

        await self.worker.process(self.queue.drain())

        key = f"_Unknown/music/files/Lonely ({song_id}).opus"
        song = await self.load_song(song_id)
        self.assertEqual(song.file, f"local://{key}")
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertTrue(await self.local.exists(key))
        self.assertFalse(await self.service.exists(ref))

    async def test_occupied_target_is_untouched(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        other_file = self.work_dir / "other.tmp"
        other_file.write_bytes(b"other")
        await self.local.put(other_file, key)

        with self.assertLogs(WORKER_LOGGER, level=logging.WARNING):
            await self.worker.process(self.queue.drain())

        song = await self.load_song(song_id)
        self.assertEqual(song.file, ref)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertTrue(await self.service.exists(ref))
        self.assertEqual(await self.service.checksum(f"local://{key}"), (hashlib.md5(b"other").hexdigest(), 5))

    async def test_enqueue_pending(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        pending_id = await self.create_song("Pending", ref, FileStatus.PENDING, None, artist_id)
        placed_id = await self.create_song("Placed", "local://somewhere/placed.opus", FileStatus.PLACED, None, artist_id)
        altered_id = await self.create_song("Altered", "local://somewhere/altered.opus", FileStatus.ALTERED, None,
                                            artist_id)
        # A new row with a file is ALTERED until the worker places it; this one it placed already
        async with self.plain() as session:
            placed = await session.get(Song, placed_id)
            placed.file_status = int(FileStatus.PLACED)
            await session.commit()
        self.queue.drain()

        await self.worker.enqueue_pending()

        self.assertEqual(self.queue.drain(), {("Song", pending_id), ("Song", altered_id)})

    async def test_a_change_of_the_file_marks_the_placed_song_altered_until_it_is_placed(self) -> None:
        song_id, _ = await self.create_placed_song()

        await asyncio.wait_for(self.save_song({"id": song_id, "title": "New title"}), LOCK_TIMEOUT)

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        await self.worker.process(self.queue.drain())
        song = await self.load_song(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.file, "local://Artist (1)/Album (1)/music/files/01 - New title (1).opus")

    async def test_a_change_outside_the_file_leaves_the_song_placed_and_out_of_the_queue(self) -> None:
        song_id, _ = await self.create_placed_song()

        await asyncio.wait_for(self.save_song({"id": song_id, "module_comments": {"meta": "seen"}}), LOCK_TIMEOUT)

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)
        self.assertEqual(self.queue.drain(), set())

    async def test_an_artist_renamed_marks_its_songs_altered(self) -> None:
        song_id, _ = await self.create_placed_song()

        async with self.tracked() as session:
            artist = await session.get(Artist, 1)
            artist.name = "Renamed"
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertIn(("Artist", 1), self.queue.drain())

    async def test_a_new_album_cover_makes_its_songs_be_written_again(self) -> None:
        song_id, _ = await self.create_placed_song()

        async with self.tracked() as session:
            album = await session.get(Album, 1)
            album.cover = "local://elsewhere/cover.webp"
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertEqual(self.queue.drain(), {("AlbumPicture", 1)})

    async def test_a_song_with_a_cover_of_its_own_stays_placed_on_a_new_album_cover(self) -> None:
        song_id, _ = await self.create_placed_song()
        async with self.plain() as session:
            song = await session.get(Song, song_id)
            song.cover = "local://own/song.webp"
            await session.commit()

        async with self.tracked() as session:
            album = await session.get(Album, 1)
            album.cover = "local://elsewhere/cover.webp"
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)
        self.assertEqual(self.queue.drain(), {("AlbumPicture", 1)})

    async def test_a_new_song_cover_makes_the_song_altered(self) -> None:
        song_id, _ = await self.create_placed_song()

        await asyncio.wait_for(self.save_song({"id": song_id, "cover": "local://own/song.webp"}), LOCK_TIMEOUT)

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertIn(("Song", song_id), self.queue.drain())

    async def test_a_new_genre_of_the_song_makes_it_altered(self) -> None:
        song_id, _ = await self.create_placed_song()
        genre_id = await self.create_genre("Rock")
        self.queue.drain()

        async with self.tracked() as session:
            session.add(GenreSong(song_id=song_id, genre_id=genre_id, sort=0))
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertIn(("Song", song_id), self.queue.drain())

    async def test_a_new_name_of_a_genre_of_the_song_makes_it_altered(self) -> None:
        song_id, _ = await self.create_placed_song()
        genre_id = await self.create_genre("Rock")
        async with self.tracked() as session:
            session.add(GenreSong(song_id=song_id, genre_id=genre_id, sort=0))
            await session.commit()
        await self.worker.process(self.queue.drain())
        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)

        async with self.tracked() as session:
            genre = await session.get(Genre, genre_id)
            genre.name = "Metal"
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertIn(("Genre", genre_id), self.queue.drain())

    async def test_an_artist_image_alone_leaves_the_songs_placed(self) -> None:
        song_id, _ = await self.create_placed_song()

        async with self.tracked() as session:
            artist = await session.get(Artist, 1)
            artist.image = "local://elsewhere/artist.webp"
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)
        self.assertEqual(self.queue.drain(), {("ArtistPicture", 1)})

    async def test_enqueue_placed_queues_only_the_placed_songs_with_a_file(self) -> None:
        artist_id = await self.create_artist("Artist")
        placed_id = await self.create_song("Placed", "local://somewhere/placed.opus", FileStatus.PLACED, None, artist_id)
        await self.create_song("Pending", "temp://somewhere/pending.opus", FileStatus.PENDING, None, artist_id)
        await self.create_song("Altered", "local://somewhere/altered.opus", FileStatus.ALTERED, None, artist_id)
        await self.create_song("Failed", "local://somewhere/failed.opus", FileStatus.FAILED, None, artist_id)
        await self.create_song("Without file", None, FileStatus.PLACED, None, artist_id)
        # A new row with a file is ALTERED until the worker places it; this one is placed already
        async with self.plain() as session:
            placed = await session.get(Song, placed_id)
            placed.file_status = int(FileStatus.PLACED)
            await session.commit()
        self.queue.drain()

        queued = await self.worker.enqueue_placed()

        self.assertEqual(queued, 1)
        self.assertEqual(self.queue.drain(), {("Song", placed_id)})

    async def test_a_new_external_id_leaves_the_file_of_the_song(self) -> None:
        song_id, _ = await self.create_placed_song()

        async with self.tracked() as session:
            session.add(SongExternalId(
                song_id=song_id,
                provider="youtube.com",
                key_type="id",
                external_id="dQw4w9WgXcQ",
                source="manual",
            ))
            await session.commit()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)
        self.assertEqual(self.queue.drain(), set())

    async def test_api_file_change_waits_for_worker_move(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        new_ref = await self.stage_file("two.tmp.opus", CONTENT + b"2")
        worker_task, release = await self.start_paused_worker(self.queue.drain())

        api_task = asyncio.create_task(self.save_song({"id": song_id, "file": new_ref}))
        await self.finish_blocked_api(worker_task, release, api_task)

        # The API read the row after the worker commit, so the file the worker placed is the old ref
        key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        song = await self.load_song(song_id)
        self.assertEqual(song.file, new_ref)
        self.assertEqual(self.queue.drain_trash(), {f"local://{key}"})
        await self.worker.trash_refs({f"local://{key}"})
        self.assertFalse(await self.local.exists(key))
        self.assertTrue((self.root / "catalog" / ".trash" / key).exists())

    async def test_api_title_change_waits_for_worker_move(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        worker_task, release = await self.start_paused_worker(self.queue.drain())

        api_task = asyncio.create_task(self.save_song({"id": song_id, "title": "New title"}))
        await self.finish_blocked_api(worker_task, release, api_task)
        await asyncio.wait_for(self.worker.process(self.queue.drain()), LOCK_TIMEOUT)

        new_key = "Artist (1)/Album (1)/music/files/01 - New title (1).opus"
        old_key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        song = await self.load_song(song_id)
        self.assertEqual(song.title, "New title")
        self.assertEqual(song.file, f"local://{new_key}")
        self.assertTrue(await self.local.exists(new_key))
        self.assertFalse(await self.local.exists(old_key))

    async def test_api_delete_waits_for_worker_move(self) -> None:
        ref = await self.stage_file("one.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        worker_task, release = await self.start_paused_worker(self.queue.drain())

        api_task = asyncio.create_task(self.delete_song(song_id))
        await self.finish_blocked_api(worker_task, release, api_task)

        # A deleted song keeps its row, without file; the placed file goes to the trash
        key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        async with self.plain() as session:
            song = await session.get(Song, song_id)
        self.assertIsNotNone(song.deleted_at)
        self.assertIsNone(song.file)
        self.assertEqual(self.queue.drain_trash(), {f"local://{key}"})
        await self.worker.trash_refs({f"local://{key}"})
        self.assertFalse(await self.local.exists(key))
        self.assertTrue((self.root / "catalog" / ".trash" / key).exists())

    async def test_replacing_placed_file_trashes_the_old_one(self) -> None:
        song_id, placed_ref = await self.create_placed_song()
        new_ref = await self.stage_file("two.tmp.opus", CONTENT + b"2")

        await asyncio.wait_for(self.save_song({"id": song_id, "file": new_ref}), LOCK_TIMEOUT)

        self.assertEqual(self.queue.drain_trash(), {placed_ref})
        await self.worker.trash_refs({placed_ref})
        _, key = self.service.split_ref(placed_ref)
        self.assertFalse(await self.local.exists(key))
        self.assertTrue((self.root / "catalog" / ".trash" / key).exists())

    async def test_a_redownloaded_file_takes_the_place_of_the_old_one(self) -> None:
        # The song gets a new staged file, PENDING again: its target is the old file, which no row holds any more
        song_id, placed_ref = await self.create_placed_song()
        new_content = CONTENT + b"2"
        new_ref = await self.stage_file("two.tmp.opus", new_content)
        await asyncio.wait_for(self.save_song({"id": song_id, "file": new_ref, "file_status": FileStatus.PENDING}),
                               LOCK_TIMEOUT)

        trash_refs = self.queue.drain_trash()
        await self.worker.process(self.queue.drain(), frozenset(trash_refs))
        await self.worker.trash_refs(trash_refs)

        song = await self.load_song(song_id)
        _, key = self.service.split_ref(placed_ref)
        self.assertEqual(song.file, placed_ref)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.md5, hashlib.md5(new_content).hexdigest())
        self.assertEqual((self.root / "catalog" / key).read_bytes(), new_content)
        self.assertEqual((self.root / "catalog" / ".trash" / key).read_bytes(), CONTENT)

    async def test_trash_refs_leaves_a_ref_another_row_uses(self) -> None:
        song_id, placed_ref = await self.create_placed_song()
        artist_id = await self.create_artist("Other")
        await self.create_song("Twin", placed_ref, FileStatus.PLACED, None, artist_id)

        await self.worker.trash_refs({placed_ref})

        self.assertTrue(await self.service.exists(placed_ref))
        _, key = self.service.split_ref(placed_ref)
        self.assertFalse((self.root / "catalog" / ".trash" / key).exists())

    async def test_removing_all_albums_reaches_the_tracker(self) -> None:
        song_id, _ = await self.create_placed_song()

        await asyncio.wait_for(self.save_song({"id": song_id, "albums": []}), LOCK_TIMEOUT)

        self.assertIn(("Song", song_id), self.queue.drain())

    def make_tagging_worker(self, tags: FakeOpusTags) -> FilePlacementWorker:
        # A worker whose tags change the content of the file, so the tests can see them
        self.service.tags = tags
        return FilePlacementWorker(self.plain, self.service, "local", self.queue)

    async def test_first_placement_writes_the_tags_in_staging_before_the_move(self) -> None:
        tags = FakeOpusTags()
        worker = self.make_tagging_worker(tags)
        ref = await self.stage_file("tagged.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)

        await worker.process(self.queue.drain())

        # One write, in the staging folder; the placed file is the tagged one and the database knows its new checksum
        self.assertEqual(len(tags.written), 1)
        self.assertTrue(Path(tags.written[0][0]).is_relative_to(self.root / "temp"))
        key = "Artist (1)/Album (1)/music/files/01 - Song (1).opus"
        expected = CONTENT + TAGS_MARK
        self.assertEqual((self.root / "catalog" / key).read_bytes(), expected)
        song = await self.load_song(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.md5, hashlib.md5(expected).hexdigest())
        self.assertEqual(song.size, len(expected))

    async def test_a_change_of_the_song_rewrites_the_tags_of_the_placed_file(self) -> None:
        tags = FakeOpusTags()
        worker = self.make_tagging_worker(tags)
        ref = await self.stage_file("tagged.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)
        await worker.process(self.queue.drain())
        self.queue.drain()

        await asyncio.wait_for(self.save_song({"id": song_id, "title": "New title"}), LOCK_TIMEOUT)
        await worker.process(self.queue.drain())

        # Written again, now in the catalog, and the file moved to the key of the new title with the new checksum
        self.assertEqual(len(tags.written), 2)
        self.assertTrue(Path(tags.written[1][0]).is_relative_to(self.root / "catalog"))
        self.assertEqual(tags.written[1][1], [("TITLE", "New title")])
        new_key = "Artist (1)/Album (1)/music/files/01 - New title (1).opus"
        expected = CONTENT + TAGS_MARK + TAGS_MARK
        self.assertEqual((self.root / "catalog" / new_key).read_bytes(), expected)
        song = await self.load_song(song_id)
        self.assertEqual(song.file, f"local://{new_key}")
        self.assertEqual(song.md5, hashlib.md5(expected).hexdigest())
        self.assertEqual(song.size, len(expected))

    async def test_a_change_of_the_album_rewrites_the_tags_in_place(self) -> None:
        song_id, placed_ref = await self.create_placed_song()
        tags = FakeOpusTags()
        worker = self.make_tagging_worker(tags)
        self.queue.add("Song", song_id)

        await worker.process(self.queue.drain())

        # The key did not change, the file was tagged where it is
        self.assertEqual(len(tags.written), 1)
        song = await self.load_song(song_id)
        self.assertEqual(song.file, placed_ref)
        self.assertEqual(song.md5, hashlib.md5(CONTENT + TAGS_MARK).hexdigest())

    async def test_failing_tags_keep_a_pending_song_in_staging_untouched(self) -> None:
        worker = self.make_tagging_worker(FakeOpusTags(fail=True))
        ref = await self.stage_file("tagged.tmp.opus", CONTENT)
        artist_id = await self.create_artist("Artist")
        album_id = await self.create_album("Album", artist_id)
        song_id = await self.create_song("Song", ref, FileStatus.PENDING, album_id, artist_id)

        with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
            await worker.process(self.queue.drain())

        self.assertIn("tags cannot be written", logs.output[0])
        song = await self.load_song(song_id)
        self.assertEqual(song.file, ref)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(await list_keys(self.local, ""), [])
        _, staged_key = self.service.split_ref(ref)
        self.assertEqual((self.root / "temp" / staged_key).read_bytes(), CONTENT)

    async def test_failing_tags_leave_a_placed_song_where_it_is(self) -> None:
        song_id, placed_ref = await self.create_placed_song()
        before = await self.load_song(song_id)
        await asyncio.wait_for(self.save_song({"id": song_id, "title": "New title"}), LOCK_TIMEOUT)
        worker = self.make_tagging_worker(FakeOpusTags(fail=True))

        with self.assertLogs(WORKER_LOGGER, level="ERROR"):
            await worker.process(self.queue.drain())

        # Same file, same checksum: the audio is never lost, and the song waits ALTERED for the next time
        song = await self.load_song(song_id)
        self.assertEqual(song.file, placed_ref)
        self.assertEqual(song.md5, before.md5)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        _, key = self.service.split_ref(placed_ref)
        self.assertEqual((self.root / "catalog" / key).read_bytes(), CONTENT)

    # region Pictures

    async def create_playlist(self, name: str, cover: str | None) -> int:
        # Playlist through a tracked session
        async with self.tracked() as session:
            playlist = Playlist(name=name, public=False, cover=cover)
            session.add(playlist)
            await session.commit()
            return playlist.id

    async def give_song_cover(self, song_id: int) -> None:
        # A staged cover saved into the song as the API saves it, then placed with the song
        ref = await self.stage_file("cover.tmp.webp", PICTURE)
        await asyncio.wait_for(self.save_song({"id": song_id, "cover": ref}), LOCK_TIMEOUT)
        await self.worker.process(self.queue.drain(), frozenset(self.queue.drain_trash()))

    async def test_the_cover_of_a_song_goes_to_a_folder_of_its_own(self) -> None:
        song_id, _ = await self.create_placed_song()

        await self.give_song_cover(song_id)

        song = await self.load_song(song_id)
        self.assertEqual(song.cover, f"local://Artist (1)/Album (1)/music/images/Song (1)/{PICTURE_NAME}")
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertTrue(await self.service.exists(song.cover))
        self.assertEqual(await list_keys(self.staging, ""), [])

    async def test_the_cover_of_a_song_never_shares_its_file_with_the_one_of_the_album(self) -> None:
        # The same picture for both: moving the song to another album leaves the cover of the album where it was
        song_id, _ = await self.create_placed_song()
        album_ref = await self.stage_file("album.tmp.webp", PICTURE)
        async with self.tracked() as session:
            album = await session.get(Album, 1)
            album.cover = album_ref
            await session.commit()
        await self.worker.process(self.queue.drain())
        await self.give_song_cover(song_id)
        album_id = await self.create_album("Other", 1)
        await asyncio.wait_for(self.save_song({"id": song_id, "albums": [{"album_id": album_id, "is_primary": True}]}),
                               LOCK_TIMEOUT)

        await self.worker.process(self.queue.drain())

        async with self.plain() as session:
            album = await session.get(Album, 1)
        song = await self.load_song(song_id)
        self.assertEqual(album.cover, f"local://Artist (1)/Album (1)/music/images/{PICTURE_NAME}")
        self.assertEqual(song.cover, f"local://Artist (1)/Other (2)/music/images/Song (1)/{PICTURE_NAME}")
        self.assertTrue(await self.service.exists(album.cover))
        self.assertTrue(await self.service.exists(song.cover))

    async def test_the_cover_of_a_song_moves_with_the_name_of_its_album(self) -> None:
        song_id, _ = await self.create_placed_song()
        await self.give_song_cover(song_id)
        old_ref = (await self.load_song(song_id)).cover

        async with self.tracked() as session:
            album = await session.get(Album, 1)
            album.name = "Renamed"
            await session.commit()
        await self.worker.process(self.queue.drain())

        song = await self.load_song(song_id)
        self.assertEqual(song.cover, f"local://Artist (1)/Renamed (1)/music/images/Song (1)/{PICTURE_NAME}")
        self.assertTrue(await self.service.exists(song.cover))
        self.assertFalse(await self.service.exists(old_ref))

    async def test_a_playlist_cover_goes_to_the_folder_of_the_playlist_and_follows_its_name(self) -> None:
        ref = await self.stage_file("playlist.tmp.webp", PICTURE)
        playlist_id = await self.create_playlist("Rock", ref)
        self.assertEqual(self.queue.drain(), {("Playlist", playlist_id)})

        await self.worker.process({("Playlist", playlist_id)})
        async with self.plain() as session:
            placed = (await session.get(Playlist, playlist_id)).cover
        self.assertEqual(placed, f"local://_Playlists/Rock (1)/images/{PICTURE_NAME}")

        async with self.tracked() as session:
            playlist = await session.get(Playlist, playlist_id)
            playlist.name = "Pop"
            await session.commit()
        await self.worker.process(self.queue.drain())

        async with self.plain() as session:
            moved = (await session.get(Playlist, playlist_id)).cover
        self.assertEqual(moved, f"local://_Playlists/Pop (1)/images/{PICTURE_NAME}")
        self.assertTrue(await self.service.exists(moved))
        self.assertFalse(await self.service.exists(placed))

    async def test_a_new_source_of_a_playlist_leaves_its_cover_alone(self) -> None:
        playlist_id = await self.create_playlist("Rock", None)
        self.queue.drain()

        async with self.tracked() as session:
            playlist = await session.get(Playlist, playlist_id)
            playlist.sources = [{"id": "one", "type": "test", "ref": {}}]
            await session.commit()

        self.assertEqual(self.queue.drain(), set())

    async def test_a_deleted_playlist_takes_its_cover_to_the_trash(self) -> None:
        ref = await self.stage_file("playlist.tmp.webp", PICTURE)
        playlist_id = await self.create_playlist("Rock", ref)
        await self.worker.process(self.queue.drain())
        async with self.plain() as session:
            placed = (await session.get(Playlist, playlist_id)).cover

        async with self.tracked() as session:
            await session.delete(await session.get(Playlist, playlist_id))
            await session.commit()

        self.assertEqual(self.queue.drain_trash(), {placed})
        await self.worker.trash_refs({placed})
        _, key = self.service.split_ref(placed)
        self.assertFalse(await self.local.exists(key))
        self.assertTrue((self.root / "catalog" / ".trash" / key).exists())

    async def test_enqueue_pending_queues_the_song_and_playlist_covers_left_in_staging(self) -> None:
        song_id, _ = await self.create_placed_song()
        playlist_id = await self.create_playlist("Rock", "temp://left.webp")
        async with self.plain() as session:
            song = await session.get(Song, song_id)
            song.cover = "temp://left-song.webp"
            await session.commit()
        self.queue.drain()

        await self.worker.enqueue_pending()

        self.assertEqual(self.queue.drain(), {("SongPicture", song_id), ("PlaylistPicture", playlist_id)})

    # endregion

    async def test_an_altered_song_is_tagged_and_placed(self) -> None:
        song_id, placed_ref = await self.create_placed_song()
        tags = FakeOpusTags()
        worker = self.make_tagging_worker(tags)
        async with self.plain() as session:
            song = await session.get(Song, song_id)
            song.file_status = int(FileStatus.ALTERED)
            await session.commit()

        await worker.process({("Song", song_id)})

        self.assertEqual(len(tags.written), 1)
        song = await self.load_song(song_id)
        self.assertEqual(song.file, placed_ref)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.md5, hashlib.md5(CONTENT + TAGS_MARK).hexdigest())


if __name__ == "__main__":
    unittest.main()
