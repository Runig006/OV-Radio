import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

import ov_radio.models  # noqa: F401  (imports every model so the metadata is complete)
from ov_radio.config import get_settings
from ov_radio.database import enable_sqlite_foreign_keys
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.staging_files_backend import StagingFilesBackend
from ov_radio.models.base import Base
from ov_radio.models.playlist import Playlist
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.setting import Setting
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import User
from ov_radio.modules.base.loader import get_module_registry
from ov_radio.modules.base.settings_definitions import get_setting_definitions
from ov_radio.modules.base.settings_store import seed_default_settings
from ov_radio.workers.system.change_queue import ChangeQueue
from ov_radio.workers.system.change_tracker import TrackedSession
from tests.fake_audio_converter import FakeAudioConverter

SCRATCH_DIR = Path(".openclaw/tmp/v2-test/sync")
FILE_CONTENT = b"OggS" + bytes(60)

# Seconds a test may wait before it fails instead of hanging
WAIT_LIMIT = 20


class SyncDatabaseCase(unittest.IsolatedAsyncioTestCase):
    # A scratch SQLite database with the whole schema, a local storage and a staging storage in a scratch folder.
    # The services that reach for the cached file service and change queue get the ones of the test.
    # The settings, the registry and the definitions are cached by the app: they are rebuilt for the plugins folder given.

    async def open_database(self, plugins_dir: Path | None = None) -> None:
        # Scratch folder inside the project, removed after the engine is disposed
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        self.db_temp_dir = tempfile.TemporaryDirectory(dir=SCRATCH_DIR)
        self.addCleanup(self.db_temp_dir.cleanup)
        self.db_root = Path(self.db_temp_dir.name).resolve()
        self.work_dir = self.db_root / "work"
        self.work_dir.mkdir()

        # Model validation reads the storage names from the settings: "local" and "temp" are known here
        variables = {"OV_RADIO_STORAGE_URLS": json.dumps({"local": "file:///unused"})}
        if plugins_dir is not None:
            variables["OV_RADIO_PLUGINS_DIR"] = str(plugins_dir)
        environment = mock.patch.dict(os.environ, variables)
        environment.start()
        self.addCleanup(environment.stop)
        self.reset_caches()
        self.addCleanup(self.reset_caches)

        # Database with foreign keys on and the whole schema
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{(self.db_root / 'test.sqlite3').as_posix()}",
            connect_args={"timeout": 30},
        )
        event.listen(self.engine.sync_engine, "connect", enable_sqlite_foreign_keys)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.addAsyncCleanup(self.engine.dispose)

        # Tracked sessions produce changes, the workers use plain ones
        self.tracked = async_sessionmaker(self.engine, expire_on_commit=False, sync_session_class=TrackedSession)
        self.plain = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.plain() as session:
            await seed_default_settings(session)
            user = User(name="alex", password="x", permissions=[])
            session.add(user)
            await session.commit()
            self.user_id = user.id

        # Storages and file service
        self.local = LocalBackend(self.db_root / "catalog", self.work_dir)
        self.staging = StagingFilesBackend(
            LocalBackend(self.db_root / "temp", self.work_dir),
            "temp",
            1024 * 1024,
            frozenset({".opus"}),
        )
        self.service = FileService({"local": self.local, "temp": self.staging}, self.work_dir)

        # The change queue and the file service of this test instead of the process-wide ones
        self.change_queue = ChangeQueue()
        for target in (
            "ov_radio.workers.system.change_tracker.get_change_queue",
            "ov_radio.services.song_intake.get_change_queue",
        ):
            patcher = mock.patch(target, return_value=self.change_queue)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch("ov_radio.services.song_intake.get_file_service", return_value=self.service)
        patcher.start()
        self.addCleanup(patcher.stop)

        # The files of the tests are not audio: the intake gets a converter that only renames them
        FakeAudioConverter.converted = []
        FakeAudioConverter.bitrates = []
        patcher = mock.patch("ov_radio.services.song_intake.AudioConverter", FakeAudioConverter)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reset_caches(self) -> None:
        get_settings.cache_clear()
        get_module_registry.cache_clear()
        get_setting_definitions.cache_clear()

    # region Helpers

    async def load_song(self, song_id: int) -> Song:
        # Song as stored with its external ids, read through a plain session
        async with self.plain() as session:
            query = select(Song).where(Song.id == song_id).options(selectinload(Song.external_ids))
            song = await session.scalar(query)
        self.assertIsNotNone(song)
        return song

    async def count_songs(self) -> int:
        async with self.plain() as session:
            return await session.scalar(select(func.count(Song.id)))

    async def set_setting(self, key: str, value: Any) -> None:
        async with self.plain() as session:
            setting = await session.scalar(select(Setting).where(Setting.key == key))
            if setting is None:
                session.add(Setting(key=key, value=value))
            else:
                setting.value = value
            await session.commit()

    async def list_keys(self, backend: LocalBackend | StagingFilesBackend) -> list[str]:
        keys: list[str] = []
        async for key in backend.iter_files(""):
            keys.append(key)
        return keys

    async def make_song(self, key: str, file_status: int = FileStatus.PLACED, file: str | None = None, provider: str = "fake") -> int:
        # A song with an external id of the given provider (a source type), saved straight in the database
        async with self.plain() as session:
            song = Song(
                title=f"Title {key}",
                file=file,
                file_status=file_status,
                info_status=InfoStatus.PENDING,
                origin=SongOrigin.UPLOAD,
            )
            session.add(song)
            await session.flush()
            session.add(SongExternalId(song_id=song.id, provider=provider, external_id=key, source="test", extras={}))
            await session.commit()
            return song.id

    async def make_playlist(self, sources: list[dict[str, Any]] | None = None, name: str = "list") -> int:
        async with self.plain() as session:
            playlist = Playlist(user_id=self.user_id, name=name, public=False, sources=sources)
            session.add(playlist)
            await session.commit()
            return playlist.id

    async def add_playlist_row(self, playlist_id: int, song_id: int, sort: int, source_id: str | None) -> None:
        async with self.plain() as session:
            session.add(PlaylistSong(playlist_id=playlist_id, song_id=song_id, sort=sort, source_id=source_id))
            await session.commit()

    async def read_rows(self, playlist_id: int) -> list[tuple[int, str | None]]:
        # (song id, source id) of the rows of the playlist in order
        async with self.plain() as session:
            query = select(PlaylistSong).where(PlaylistSong.playlist_id == playlist_id).order_by(PlaylistSong.sort)
            rows = (await session.scalars(query)).all()
        result: list[tuple[int, str | None]] = []
        for row in rows:
            result.append((row.song_id, row.source_id))
        return result

    async def read_sources(self, playlist_id: int) -> list[dict[str, Any]]:
        async with self.plain() as session:
            playlist = await session.get(Playlist, playlist_id)
        return playlist.sources

    # endregion
