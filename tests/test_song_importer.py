import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

import av  # noqa: E402
import numpy  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from PIL import Image  # noqa: E402
from sqlmodel import SQLModel, select  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.audio.cover import read_cover  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.ingest.song_importer import SongImporter  # noqa: E402
from ov_radio.models import Song, SongExternalId, SongStatus  # noqa: E402
from ov_radio.modules import Modules  # noqa: E402
from ov_radio.modules.source.youtube.youtube_downloader import YoutubeDownloader  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ["DATABASE_URL"]


def make_opus(path: Path, seconds: float = 1.0) -> None:
    # A real Opus file: a quiet 440 Hz tone, as test_loudness makes them
    rate: int = 48000
    with av.open(str(path), "w", format="ogg") as container:
        stream: av.audio.stream.AudioStream = container.add_stream("libopus", rate=rate)
        stream.layout = "stereo"
        samples: int = int(rate * seconds)
        tone: numpy.ndarray = (numpy.sin(2 * math.pi * 440 * numpy.arange(samples) / rate) * 0.5).astype(numpy.float32)
        planes: numpy.ndarray = numpy.stack([tone, tone])
        frame: av.AudioFrame = av.AudioFrame.from_ndarray(planes, format="fltp", layout="stereo")
        frame.sample_rate = rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


def write_download(folder: Path, external_id: str, title: str, with_audio: bool) -> None:
    # What yt-dlp leaves beside a download: the info, and with it the audio and the thumbnail
    info: dict = {
        "id": external_id,
        "title": title,
        "extractor": "youtube",
        "extractor_key": "Youtube",
        "duration": 212.0,
    }
    (folder / (external_id + ".info.json")).write_text(json.dumps(info), encoding="utf-8")
    if with_audio:
        make_opus(folder / (external_id + ".opus"))
        Image.new("RGB", (64, 64), (200, 40, 40)).save(str(folder / (external_id + ".jpg")), format="JPEG")


class SongImporterTest(unittest.IsolatedAsyncioTestCase):
    # What the import of a yt-dlp folder gives: the songs with their YouTube ids, and the ones left out

    @classmethod
    def setUpClass(cls) -> None:
        os.environ["DATABASE_URL"] = DATABASE_URL
        os.environ["STORAGE_DIR"] = _TEMP.name
        get_settings.cache_clear()
        get_storage.cache_clear()
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            for table in reversed(SQLModel.metadata.sorted_tables):
                await connection.execute(table.delete())
        folder: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        # YouTube is the only source: the app starts its sources, the tests do not
        patcher = mock.patch.object(Modules, "get_sources", return_value=[YoutubeDownloader()])
        patcher.start()
        self.addCleanup(patcher.stop)

    async def import_folder(self) -> tuple[list[int], int]:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            return await SongImporter(session).import_folder(self.folder)

    async def external_links(self) -> list[tuple[int, str, str]]:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            links: list[tuple[int, str, str]] = []
            for link in (await session.exec(select(SongExternalId))).all():
                links.append((link.song_id, link.provider, link.external_id))
            return links

    async def test_a_yt_dlp_folder_imports_its_song_with_its_youtube_id(self) -> None:
        write_download(self.folder, "dQw4w9WgXcQ", "Rick Astley - Never Gonna Give You Up", with_audio=True)
        imported, skipped = await self.import_folder()
        self.assertEqual((len(imported), skipped), (1, 0))
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            song: Song = await session.get(Song, imported[0])
        self.assertEqual(song.title, "Never Gonna Give You Up")
        self.assertEqual(song.status, SongStatus.TAG_PENDING)
        self.assertEqual(await self.external_links(), [(imported[0], "youtube", "dQw4w9WgXcQ")])
        # The thumbnail went into the file
        path: Path = get_storage().inbox_file(imported[0])
        self.assertIsNotNone(read_cover(path))

    async def test_known_songs_and_folders_without_audio_are_left_out(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            known = Song(title="Known", status=SongStatus.READY)
            known.sync_external_id("youtube", "known000001")
            session.add(known)
            await session.commit()
        write_download(self.folder, "known000001", "Known", with_audio=True)
        write_download(self.folder, "noaudio00001", "No audio", with_audio=False)
        imported, skipped = await self.import_folder()
        self.assertEqual((imported, skipped), ([], 2))
        self.assertEqual(await self.external_links(), [(known.id, "youtube", "known000001")])


if __name__ == "__main__":
    unittest.main()
