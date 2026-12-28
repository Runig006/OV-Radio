import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import hashlib
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import attributes

import ov_radio.models  # noqa: F401  (imports every model so the metadata is complete)
from ov_radio.database.base import Base, utc_now
from ov_radio.database.change_queue import ChangeQueue
from ov_radio.database.change_tracker import ALBUM_PICTURE, TrackedSession
from ov_radio.database.sessions import enable_sqlite_foreign_keys
from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.radio import Radio
from ov_radio.models.radio_song import RadioSong, RadioSongOrigin
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission, User
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.stored_file import StoredFile
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import UNKNOWN_DIR, VARIOUS_DIR, PathBuilder
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.http_test_case import HttpTestCase
from ov_radio.workers.system.cleaner_worker import CleanerWorker, get_cleaner_worker
from ov_radio.workers.system.file_placement_worker import FilePlacementWorker

WORKER_LOGGER = "ov_radio.workers.system.cleaner_worker"
AUDIO = b"audio"
PICTURE_SHA1 = "a" * 40


class TestCleanerWorker(unittest.IsolatedAsyncioTestCase):
    # The cleaner over a SQLite file and a local storage in a temporary folder

    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.catalog = root / "catalog"
        self.catalog.mkdir()
        work_dir = root / "work"
        work_dir.mkdir()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{(root / 'test.sqlite3').as_posix()}")
        event.listen(self.engine.sync_engine, "connect", enable_sqlite_foreign_keys)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        tracked_sessions = async_sessionmaker(self.engine, expire_on_commit=False, sync_session_class=TrackedSession)
        self.service = FileService({"local": LocalBackend(self.catalog, work_dir)}, work_dir)
        self.queue = ChangeQueue()
        placement_worker = FilePlacementWorker(self.sessions, self.service, "local", self.queue)
        self.worker = CleanerWorker(self.sessions, tracked_sessions, self.service, placement_worker, self.queue)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_a_pass_asked_for_runs_at_once_even_with_the_cleaner_off(self) -> None:
        cleaned = asyncio.Event()

        async def clean() -> None:
            cleaned.set()

        with mock.patch.object(self.worker, "read_whole_number", mock.AsyncMock(return_value=0)), \
                mock.patch.object(self.worker, "run_steps", side_effect=clean) as run_steps:
            task = asyncio.create_task(self.worker.run())
            await asyncio.sleep(0)
            self.assertTrue(self.worker.request_pass())
            await asyncio.wait_for(cleaned.wait(), timeout=5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(run_steps.call_count, 1)
        self.assertFalse(self.worker.is_cleaning)

    async def test_a_pass_is_not_asked_for_while_one_runs(self) -> None:
        self.worker.is_cleaning = True
        self.assertFalse(self.worker.request_pass())
        self.assertFalse(self.worker.pass_requested.is_set())

    # region Helpers

    async def create_song(self, title: str, status: FileStatus, has_file: bool) -> int:
        # A song with its file where the layout puts it (no album nor artist: the unknown folder); the file is written
        # when the song has it
        async with self.sessions() as session:
            song = Song(title=title, file_status=int(status), info_status=1, origin=1)
            session.add(song)
            await session.flush()
            key = f"{UNKNOWN_DIR}/music/files/{PathBuilder.folder_name(title, song.id)}.opus"
            song.file = f"local://{key}"
            song.size = len(AUDIO)
            song.md5 = hashlib.md5(AUDIO).hexdigest()
            await session.commit()
            song_id = song.id
        if has_file:
            self.write_file(key, AUDIO)
        return song_id

    def write_file(self, key: str, content: bytes) -> None:
        path = self.catalog / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def find_key(self, song_id: int, title: str) -> str:
        return f"{UNKNOWN_DIR}/music/files/{PathBuilder.folder_name(title, song_id)}.opus"

    async def load_song(self, song_id: int) -> Song:
        async with self.sessions() as session:
            return await session.get(Song, song_id)

    async def check_songs(self, read_md5: bool = False) -> None:
        await self.worker.check_songs(await self.worker.find_checked_storages(), read_md5)

    # endregion

    # region Songs

    async def test_a_song_whose_file_is_gone_goes_missing_and_comes_back_with_it(self) -> None:
        kept_id = await self.create_song("kept", FileStatus.PLACED, True)
        gone_id = await self.create_song("gone", FileStatus.ALTERED, True)
        (self.catalog / self.find_key(gone_id, "gone")).unlink()

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.check_songs()

        self.assertEqual((await self.load_song(kept_id)).file_status, FileStatus.PLACED)
        self.assertEqual((await self.load_song(gone_id)).file_status, FileStatus.MISSING)
        self.assertEqual(self.queue.drain(), set())

        # Back in the catalog, ALTERED, and queued so the placement worker looks at it now
        self.write_file(self.find_key(gone_id, "gone"), AUDIO)
        await self.check_songs()
        self.assertEqual((await self.load_song(gone_id)).file_status, FileStatus.ALTERED)
        self.assertEqual(self.queue.drain(), {("Song", gone_id)})

    async def test_an_empty_storage_is_not_checked(self) -> None:
        # Not mounted, say: its songs are left as they are, not all made MISSING
        song_id = await self.create_song("song", FileStatus.PLACED, False)

        with self.assertLogs(WORKER_LOGGER, level="WARNING") as logs:
            await self.check_songs()

        self.assertIn("is not checked", logs.output[0])
        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)

    async def test_a_file_the_listing_missed_is_looked_for_alone(self) -> None:
        # The placement worker moved it between the listing and the check: it is there, the song stays
        other_id = await self.create_song("other", FileStatus.PLACED, True)
        song_id = await self.create_song("moved", FileStatus.PLACED, True)
        backend = self.service.backend("local")
        find_stored_files = backend.find_stored_files

        async def find_without_moved(keys: list[str]) -> dict[str, StoredFile]:
            files_by_key = await find_stored_files(keys)
            files_by_key.pop(self.find_key(song_id, "moved"))
            return files_by_key

        with mock.patch.object(backend, "find_stored_files", find_without_moved):
            await self.check_songs()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)
        self.assertEqual((await self.load_song(other_id)).file_status, FileStatus.PLACED)

    async def test_every_batch_is_looked_at(self) -> None:
        # Batches of two over five songs: the ones after the first batch are reached by their path
        song_ids = [await self.create_song(f"song {index}", FileStatus.PLACED, True) for index in range(5)]
        gone_ids = song_ids[1::2]
        for song_id in gone_ids:
            (self.catalog / self.find_key(song_id, f"song {song_ids.index(song_id)}")).unlink()

        with mock.patch("ov_radio.workers.system.cleaner_worker.BATCH_SIZE", 2):
            with self.assertLogs(WORKER_LOGGER, level="WARNING"):
                await self.check_songs()

        for song_id in song_ids:
            expected_status = FileStatus.MISSING if song_id in gone_ids else FileStatus.PLACED
            self.assertEqual((await self.load_song(song_id)).file_status, expected_status)

    async def test_a_song_changed_since_it_was_read_is_left_alone(self) -> None:
        song_id = await self.create_song("song", FileStatus.PLACED, True)
        read_song = await self.load_song(song_id)
        async with self.sessions() as session:
            song = await session.get(Song, song_id)
            song.size = 99
            await session.commit()

        self.assertFalse(await self.worker.save_song_status(read_song, FileStatus.ALTERED))
        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)

    async def test_a_file_of_another_size_goes_back_altered(self) -> None:
        song_id = await self.create_song("song", FileStatus.PLACED, True)
        self.write_file(self.find_key(song_id, "song"), AUDIO + b"X")

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.check_songs()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)
        self.assertEqual(self.queue.drain(), {("Song", song_id)})

    async def test_a_file_of_another_md5_goes_back_altered_only_when_the_pass_reads_them(self) -> None:
        # Same size, other bytes: the tags written by someone else, say
        song_id = await self.create_song("song", FileStatus.PLACED, True)
        self.write_file(self.find_key(song_id, "song"), b"AUDIO")

        await self.check_songs(read_md5=False)
        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.PLACED)

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.check_songs(read_md5=True)
        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)

    async def test_a_file_out_of_its_path_goes_back_altered(self) -> None:
        song_id = await self.create_song("song", FileStatus.PLACED, False)
        async with self.sessions() as session:
            song = await session.get(Song, song_id)
            song.file = "local://somewhere/song.opus"
            await session.commit()
        self.write_file("somewhere/song.opus", AUDIO)

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.check_songs()

        self.assertEqual((await self.load_song(song_id)).file_status, FileStatus.ALTERED)

    async def test_a_song_whose_time_is_over_leaves_no_trace(self) -> None:
        expired_id = await self.create_song("expired", FileStatus.PLACED, True)
        kept_id = await self.create_song("kept", FileStatus.PLACED, True)
        trashed_id = await self.create_song("trashed", FileStatus.PLACED, False)
        expired_ref = f"local://{self.find_key(expired_id, 'expired')}"
        async with self.sessions() as session:
            expired = await session.get(Song, expired_id)
            expired.expires_at = utc_now() - timedelta(hours=1)
            kept = await session.get(Song, kept_id)
            kept.expires_at = utc_now() + timedelta(hours=1)
            trashed = await session.get(Song, trashed_id)
            trashed.expires_at = utc_now() - timedelta(hours=1)
            trashed.deleted_at = utc_now()
            session.add(SongExternalId(song_id=expired_id, provider="youtube.com", key_type="video", external_id="gone"))
            session.add(SongExternalId(song_id=trashed_id, provider="youtube.com", key_type="video", external_id="trash"))
            await session.commit()

        with mock.patch("ov_radio.database.change_tracker.get_change_queue", return_value=self.queue):
            await self.worker.delete_expired()

        # The expired song and its external id are gone, its file waits in the queue for the storage trash
        self.assertIsNone(await self.load_song(expired_id))
        self.assertIn(expired_ref, self.queue.trash_refs)
        self.assertIsNone((await self.load_song(kept_id)).deleted_at)

        # The one the user deleted is still in the trash, with its external id
        self.assertIsNotNone((await self.load_song(trashed_id)).deleted_at)
        async with self.sessions() as session:
            external_ids = (await session.scalars(select(SongExternalId.external_id).order_by(SongExternalId.id))).all()
        self.assertEqual(list(external_ids), ["trash"])

        # The same video can be saved again
        async with self.sessions() as session:
            again = Song(title="again", file_status=int(FileStatus.REQUESTED), info_status=1, origin=1)
            session.add(again)
            await session.flush()
            session.add(SongExternalId(song_id=again.id, provider="youtube.com", key_type="video", external_id="gone"))
            await session.commit()

    async def test_a_song_whose_time_is_over_leaves_the_queue_of_a_radio_and_the_radio_is_announced(self) -> None:
        expired_id = await self.create_song("expired", FileStatus.PLACED, False)
        kept_id = await self.create_song("kept", FileStatus.PLACED, False)
        async with self.sessions() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.flush()
            radio = Radio(name="Mix")
            session.add(radio)
            await session.flush()
            session.add(RadioSong(radio_id=radio.id, song_id=expired_id, sort=0, origin=RadioSongOrigin.DISCOVERED))
            session.add(RadioSong(radio_id=radio.id, song_id=kept_id, sort=1, origin=RadioSongOrigin.HAND))
            expired = await session.get(Song, expired_id)
            expired.expires_at = utc_now() - timedelta(hours=1)
            await session.commit()
            radio_id = radio.id
        messages = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, messages)

        with mock.patch("ov_radio.database.change_tracker.get_change_queue", return_value=self.queue):
            await self.worker.delete_expired()

        async with self.sessions() as session:
            queue_song_ids = list(await session.scalars(select(RadioSong.song_id).order_by(RadioSong.id)))
            self.assertIsNotNone(await session.get(Radio, radio_id))
        self.assertEqual(queue_song_ids, [kept_id])
        received = []
        while not messages.empty():
            received.append(messages.get_nowait())
        change = {
            "kind": "radios",
            "saved": [radio_id],
            "deleted": [],
        }
        self.assertIn(change, received)

    # endregion

    # region Pictures

    async def create_album(self, cover_key: str | None) -> int:
        async with self.sessions() as session:
            album = Album(name="Album")
            session.add(album)
            await session.flush()
            if cover_key is not None:
                album.cover = f"local://{cover_key}"
            await session.commit()
            return album.id

    def find_cover_key(self, album_id: int) -> str:
        return f"{VARIOUS_DIR}/{PathBuilder.folder_name('Album', album_id)}/music/images/{PICTURE_SHA1}.webp"

    async def load_album(self, album_id: int) -> Album:
        async with self.sessions() as session:
            return await session.get(Album, album_id)

    async def test_a_picture_that_is_gone_leaves_its_row_without_it(self) -> None:
        album_id = await self.create_album(None)
        async with self.sessions() as session:
            album = await session.get(Album, album_id)
            album.cover = f"local://{self.find_cover_key(album_id)}"
            await session.commit()
        self.write_file("other.webp", b"picture")

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.worker.check_pictures(await self.worker.find_checked_storages())

        self.assertIsNone((await self.load_album(album_id)).cover)

    async def test_a_picture_out_of_its_folder_is_queued_and_one_in_it_is_not(self) -> None:
        placed_id = await self.create_album(None)
        async with self.sessions() as session:
            album = await session.get(Album, placed_id)
            album.cover = f"local://{self.find_cover_key(placed_id)}"
            await session.commit()
        self.write_file(self.find_cover_key(placed_id), b"picture")
        moved_id = await self.create_album(f"old/{PICTURE_SHA1}.webp")
        self.write_file(f"old/{PICTURE_SHA1}.webp", b"picture")

        await self.worker.check_pictures(await self.worker.find_checked_storages())

        self.assertEqual(self.queue.drain(), {(ALBUM_PICTURE, moved_id)})

    # endregion

    # region Orphans

    async def test_a_file_of_the_layout_no_row_holds_goes_to_the_trash_on_the_second_pass(self) -> None:
        await self.create_song("song", FileStatus.PLACED, True)
        orphan_key = f"{UNKNOWN_DIR}/music/files/Lost (999).opus"
        self.write_file(orphan_key, AUDIO)
        self.write_file("Not mine/file.opus", AUDIO)

        await self.worker.trash_orphans(await self.worker.find_checked_storages())
        self.assertTrue((self.catalog / orphan_key).exists())

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            await self.worker.trash_orphans(await self.worker.find_checked_storages())
        self.assertFalse((self.catalog / orphan_key).exists())
        self.assertTrue((self.catalog / ".trash" / orphan_key).exists())

        # Out of the layout: left alone
        self.assertTrue((self.catalog / "Not mine" / "file.opus").exists())

    async def test_what_only_looks_like_the_layout_is_left_alone(self) -> None:
        # Folders that end as the ones of the app, an album with its year say, and files under the folders of the app that
        # it does not name that way
        foreign_keys = [
            "Nevermind (1991)/01 - Smells Like Teen Spirit.flac",
            "Nevermind (1991)/music/files/cover.jpg",
            "Holidays (2019)/images/IMG_0001.jpg",
            f"{UNKNOWN_DIR}/notes.txt",
            f"{UNKNOWN_DIR}/music/files/Untitled.opus",
            f"{VARIOUS_DIR}/Now 40 (1998)/01 - Intro (7).opus",
        ]
        for key in foreign_keys:
            self.write_file(key, AUDIO)

        await self.worker.trash_orphans(await self.worker.find_checked_storages())
        await self.worker.trash_orphans(await self.worker.find_checked_storages())

        for key in foreign_keys:
            self.assertTrue((self.catalog / key).exists(), msg=key)
        self.assertFalse((self.catalog / ".trash").exists())

    def make_layout_song(self, song_id: int, title: str, album: Album | None, artist: Artist | None) -> Song:
        # A song in memory with what its path hangs from: its primary album, where it is on disc 2, or its primary artist
        song = Song(id=song_id, title=title)
        album_songs = []
        if album is not None:
            album_song = AlbumSong(disc=2, track=3, is_primary=True)
            attributes.set_committed_value(album_song, "album", album)
            album_songs.append(album_song)
        artist_songs = []
        if artist is not None:
            artist_song = ArtistSong(is_primary=True)
            attributes.set_committed_value(artist_song, "artist", artist)
            artist_songs.append(artist_song)
        attributes.set_committed_value(song, "album_songs", album_songs)
        attributes.set_committed_value(song, "artist_songs", artist_songs)
        return song

    def test_every_key_path_builder_makes_is_of_the_layout(self) -> None:
        # The file of a song under its album, under an album of various artists, under its artist and under nothing, and
        # the picture of an artist, an album, a song and a playlist
        artist = Artist(id=12, name="H\u00e9roes del Silencio")
        album_artist = AlbumArtist(sort=0)
        attributes.set_committed_value(album_artist, "artist", artist)
        album = Album(id=34, name="Senderos de traici\u00f3n")
        attributes.set_committed_value(album, "album_artists", [album_artist])
        various_album = Album(id=35, name="Rock en tu idioma (1988)")
        attributes.set_committed_value(various_album, "album_artists", [])
        playlist = Playlist(id=9, name="Para el coche")

        album_song = self.make_layout_song(56, "Entre dos tierras", album, None)
        various_song = self.make_layout_song(57, "Maldito duende", various_album, None)
        artist_song = self.make_layout_song(58, "Mar adentro", None, artist)
        lone_song = self.make_layout_song(59, "...", None, None)
        keys = [
            PathBuilder.song_file(album_song),
            PathBuilder.song_file(various_song, ".mp3"),
            PathBuilder.song_file(artist_song),
            PathBuilder.song_file(lone_song),
            PathBuilder.image_file(PathBuilder.artist_images_dir(artist), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.album_images_dir(album), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.album_images_dir(various_album), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.song_images_dir(album_song), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.song_images_dir(artist_song), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.song_images_dir(lone_song), PICTURE_SHA1),
            PathBuilder.image_file(PathBuilder.playlist_images_dir(playlist), PICTURE_SHA1, ".jpg"),
        ]
        for key in keys:
            self.assertTrue(self.worker.is_layout_key(key), msg=key)

    # endregion


class TestCleanerRoute(HttpTestCase):

    async def test_a_pass_is_asked_for_by_a_user_who_manages_the_settings(self) -> None:
        # The other routes of the works are for who manages the users, and that one does not ask for a pass
        await self.log_in_with("manager", [Permission.USERS_MANAGE])
        with mock.patch.object(get_cleaner_worker(), "request_pass", return_value=True) as request_pass:
            denied = await self.client.post("/works/cleaner")
            self.assertEqual(denied.status_code, 403, denied.text)
            self.assertEqual(request_pass.call_count, 0)

            await self.log_in_with("settings", [Permission.SETTINGS_MANAGE])
            allowed = await self.client.post("/works/cleaner")
            self.assertEqual(allowed.status_code, 202, allowed.text)
            expected = {
                "started": True,
            }
            self.assertEqual(allowed.json(), expected)
            self.assertEqual(request_pass.call_count, 1)
        status = await self.client.request("QUERY", "/works/status")
        self.assertEqual(status.status_code, 403, status.text)


if __name__ == "__main__":
    unittest.main()
