import ov_radio.testing.test_environment  # noqa: F401

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import ov_radio.models  # noqa: F401  (imports every model so the metadata is complete)
from ov_radio.database import enable_sqlite_foreign_keys
from ov_radio.models.base import Base
from ov_radio.models.song import FileStatus, Song
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.file_service import FileService
from ov_radio.workers.system.change_queue import ChangeQueue
from ov_radio.workers.system.missing_file_worker import MissingFileWorker

WORKER_LOGGER = "ov_radio.workers.system.missing_file_worker"


class TestMissingFileWorker(unittest.IsolatedAsyncioTestCase):
    # The worker over a SQLite file and a local storage in a temporary folder

    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.catalog = root / "catalog"
        work_dir = root / "work"
        work_dir.mkdir()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{(root / 'test.sqlite3').as_posix()}")
        event.listen(self.engine.sync_engine, "connect", enable_sqlite_foreign_keys)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.service = FileService({"local": LocalBackend(self.catalog, work_dir)}, work_dir)
        self.queue = ChangeQueue()
        self.worker = MissingFileWorker(self.sessions, self.service, self.queue)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def create_song(self, key: str, status: FileStatus, has_file: bool) -> int:
        # A song with its file at key; the file is written when the song has it
        if has_file:
            path = self.catalog / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"audio")
        async with self.sessions() as session:
            song = Song(title=key, file=f"local://{key}", file_status=int(status), info_status=1, origin=1)
            session.add(song)
            await session.commit()
            return song.id

    async def load_status(self, song_id: int) -> int:
        async with self.sessions() as session:
            return (await session.get(Song, song_id)).file_status

    async def test_a_song_whose_file_is_gone_goes_missing_and_comes_back_with_it(self) -> None:
        kept_id = await self.create_song("a/kept.opus", FileStatus.PLACED, True)
        gone_id = await self.create_song("a/gone.opus", FileStatus.ALTERED, True)
        (self.catalog / "a" / "gone.opus").unlink()

        with self.assertLogs(WORKER_LOGGER, level="WARNING"):
            self.assertEqual(await self.worker.check_files(), ([gone_id], []))

        self.assertEqual(await self.load_status(kept_id), FileStatus.PLACED)
        self.assertEqual(await self.load_status(gone_id), FileStatus.MISSING)
        self.assertEqual(self.queue.drain(), set())

        (self.catalog / "a" / "gone.opus").write_bytes(b"audio")
        self.assertEqual(await self.worker.check_files(), ([], [gone_id]))

        # Back in the catalog, ALTERED, and queued so the placement worker looks at it now
        self.assertEqual(await self.load_status(gone_id), FileStatus.ALTERED)
        self.assertEqual(self.queue.drain(), {("Song", gone_id)})

    async def test_an_empty_storage_is_not_checked(self) -> None:
        # Not mounted, say: its songs are left as they are, not all made MISSING
        song_id = await self.create_song("a/song.opus", FileStatus.PLACED, False)

        with self.assertLogs(WORKER_LOGGER, level="WARNING") as logs:
            self.assertEqual(await self.worker.check_files(), ([], []))

        self.assertIn("is not checked", logs.output[0])
        self.assertEqual(await self.load_status(song_id), FileStatus.PLACED)

    async def test_a_file_the_listing_missed_is_looked_for_alone(self) -> None:
        # The placement worker moved it between the listing and the check: it is there, the song stays
        await self.create_song("a/other.opus", FileStatus.PLACED, True)
        song_id = await self.create_song("a/moved.opus", FileStatus.PLACED, True)

        with mock.patch.object(self.worker, "list_keys", return_value={"a/other.opus"}):
            self.assertEqual(await self.worker.check_files(), ([], []))

        self.assertEqual(await self.load_status(song_id), FileStatus.PLACED)

    async def test_a_song_changed_since_it_was_read_is_left_alone(self) -> None:
        song_id = await self.create_song("a/song.opus", FileStatus.PLACED, False)
        await self.create_song("a/other.opus", FileStatus.PLACED, True)
        async with self.sessions() as session:
            song = await session.get(Song, song_id)
            song.file = "local://a/other.opus"
            await session.commit()

        saved = await self.worker.save_statuses([(song_id, "local://a/song.opus")], (FileStatus.PLACED,),
                                                FileStatus.MISSING)

        self.assertEqual(saved, [])
        self.assertEqual(await self.load_status(song_id), FileStatus.PLACED)


if __name__ == "__main__":
    unittest.main()
