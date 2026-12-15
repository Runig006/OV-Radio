import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from mutagen.id3 import ID3, TIT2, TPE1  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.results import Download  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.exceptions import FieldErrors, InvalidReference  # noqa: E402
from ov_radio.models import Song, SongAddition, SongStatus, User  # noqa: E402
from ov_radio.modules import Modules, get_modules  # noqa: E402
from ov_radio.modules.source import Downloader  # noqa: E402
from ov_radio.modules.source.youtube.youtube_downloader import YoutubeDownloader  # noqa: E402
from ov_radio.repositories import SongRepository  # noqa: E402
from ov_radio.services.song_addition_service import SongAdditionService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402
from ov_radio.workers import AddWorker  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ["DATABASE_URL"]
# Ten silent MPEG frames of 128 kbps: the audio of every test mp3
MP3_FRAMES = b"\xff\xfb\x90\x00" + bytes(413)


def mp3(title: str | None = None, artist: str | None = None) -> bytes:
    # A short silent mp3, with a title and an artist in its tags when given
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "song.mp3"
        path.write_bytes(MP3_FRAMES * 40)
        tags = ID3()
        if title is not None:
            tags.add(TIT2(encoding=3, text=title))
        if artist is not None:
            tags.add(TPE1(encoding=3, text=artist))
        tags.save(str(path))
        return path.read_bytes()


def archive(files: dict[str, bytes]) -> io.BytesIO:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as packed:
        for name, data in files.items():
            packed.writestr(name, data)
    output.seek(0)
    return output


class Recorder:
    # Stands for a worker: keeps what it was handed, ids or whole listings
    def __init__(self) -> None:
        self.pushed: list[int] = []

    def push(self, item_id: int) -> None:
        self.pushed.append(item_id)

    async def take(self, session: AsyncSession, result) -> None:
        for song in result.to_download:
            self.pushed.append(song.id)


class FakeDownloader:
    # Stands for a source module: "pl" is a playlist, any other text one video
    NAME = "fake"

    @classmethod
    def parse_reference(cls, reference: str) -> tuple[str, str]:
        if reference == "bad":
            raise InvalidReference("invalid")
        return ("playlist" if reference == "pl" else "video"), reference

    def url_for(self, external_id: str) -> str:
        return "https://fake/" + external_id

    async def list_downloads(self, kind: str, reference: str) -> list[Download]:
        if reference == "down":
            raise RuntimeError("Service down")
        if kind == "video":
            return [self.download(reference)]
        live = self.download("live")
        live.error = "Live"
        return [self.download("known"), self.download("new"), self.download("new"), live]

    def download(self, external_id: str) -> Download:
        return Download(provider=self.NAME, external_id=external_id, title=external_id.title(),
                        url=self.url_for(external_id))


class DetectTest(unittest.TestCase):
    # Which source takes a link or an id, and what the refusals are called

    def setUp(self) -> None:
        # Only YouTube is a source here: the app starts its sources, the tests do not
        patcher = mock.patch.object(Modules, "get_sources", return_value=[YoutubeDownloader()])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_link_or_an_id_finds_its_service(self) -> None:
        source, kind, canonical = get_modules().detect_source("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual((source.NAME, kind, canonical), ("youtube", "video", "dQw4w9WgXcQ"))
        source, kind, canonical = get_modules().detect_source("dQw4w9WgXcQ")
        self.assertEqual((source.NAME, kind, canonical), ("youtube", "video", "dQw4w9WgXcQ"))

    def test_a_channel_is_refused_as_one(self) -> None:
        with self.assertRaises(InvalidReference) as raised:
            get_modules().detect_source("https://www.youtube.com/@someone")
        self.assertEqual(raised.exception.code, "channel")

    def test_garbage_is_invalid(self) -> None:
        with self.assertRaises(InvalidReference) as raised:
            get_modules().detect_source("esto no es un enlace")
        self.assertEqual(raised.exception.code, "invalid")

    def test_a_reference_two_services_take_is_ambiguous(self) -> None:
        class SecondDownloader(Downloader):
            # Takes any id, so it fits the bare ids YouTube takes too
            NAME = "second"

            @classmethod
            def parse_reference(cls, reference: str) -> tuple[str, str]:
                return "video", reference

            def url_for(self, external_id: str) -> str:
                return "https://second/" + external_id

            async def list_downloads(self, kind: str, reference: str) -> list[Download]:
                return []

            async def download_file(self, download: Download, folder: Path) -> Path:
                return folder

        with mock.patch.object(Modules, "get_sources", return_value=[YoutubeDownloader(), SecondDownloader()]):
            with self.assertRaises(InvalidReference) as raised:
                get_modules().detect_source("dQw4w9WgXcQ")
        self.assertEqual(raised.exception.code, "ambiguous")


class AddingTest(unittest.IsolatedAsyncioTestCase):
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
        self.downloads = Recorder()
        self.additions = Recorder()
        self.tags = Recorder()
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            self.user = User(name="adder", password="x", permissions=["downloads.manage"])
            session.add(self.user)
            await session.commit()

    def service(self, session: AsyncSession) -> SongAdditionService:
        return SongAdditionService(session, EventHub(present_event), self.additions, self.tags)

    async def songs(self, song_ids: list[int]) -> dict[int, Song]:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            found: dict[int, Song] = {}
            for song in await SongRepository(session).with_relations(song_ids):
                found[song.id] = song
            return found

    async def test_links_are_checked_like_playlist_sources(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            with mock.patch.object(Modules, "get_sources", return_value=[FakeDownloader()]):
                with self.assertRaises(FieldErrors) as raised:
                    await self.service(session).add(self.user, ["pl", "bad", "pl"])
        self.assertEqual(raised.exception.errors, {"references.1": "invalid", "references.2": "duplicate"})
        # All or none: nothing waits for the worker
        self.assertEqual(self.additions.pushed, [])

    async def test_the_add_worker_lists_links_like_a_playlist(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            known = Song(title="Known", status=SongStatus.READY, expires_at=datetime(2999, 1, 1, tzinfo=UTC))
            known.sync_external_id("fake", "known")
            session.add(known)
            await session.commit()
            with mock.patch.object(Modules, "get_sources", return_value=[FakeDownloader()]):
                saved = await self.service(session).add(self.user, ["pl", "down", "solo"])
        addition_ids: list[int] = []
        for addition in saved:
            addition_ids.append(addition.id)
        # Saved and queued; nothing listed inside the request
        self.assertEqual(self.additions.pushed, addition_ids)
        self.assertIsNone(saved[0].listed_at)
        worker = AddWorker(self.engine, EventHub(present_event), self.downloads)
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            with mock.patch.object(Modules, "get_sources", return_value=[FakeDownloader()]):
                await worker.handle(session, addition_ids)
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            playlist, down, solo = [await session.get(SongAddition, addition_id) for addition_id in addition_ids]
            known_song = await session.get(Song, known.id)
        self.assertIsNotNone(playlist.listed_at)
        self.assertEqual(playlist.known_ids, [known.id])
        self.assertEqual(len(playlist.created_ids), 1)
        # The live item is left out by the service rules
        self.assertEqual(playlist.skipped, 1)
        self.assertEqual((down.error, down.message, down.created_ids), ("unlisted", "Service down", []))
        self.assertEqual(len(solo.created_ids), 1)
        self.assertEqual(sorted(self.downloads.pushed), sorted(playlist.created_ids + solo.created_ids))
        # Added by hand, it is kept for good
        self.assertIsNone(known_song.expires_at)

    async def test_files_and_archives_go_to_the_tagger(self) -> None:
        # The info is YouTube's: the source of YouTube is there, as the app starts it
        patcher = mock.patch.object(Modules, "get_sources", return_value=[YoutubeDownloader()])
        patcher.start()
        self.addCleanup(patcher.stop)
        info = {
            "id": "dQw4w9WgXcQ",
            "title": "Rick Astley - Never Gonna Give You Up",
            "extractor": "youtube",
            "extractor_key": "Youtube",
        }
        packed = archive({
            "Band/01 Tagged.mp3": mp3("Tagged title", "Tag Band"),
            "Other/01 Tagged.mp3": mp3(),
            "yt/dQw4w9WgXcQ.mp3": mp3(),
            "yt/dQw4w9WgXcQ.info.json": json.dumps(info).encode(),
            "notes.txt": b"not audio",
            "../escape.mp3": mp3(),
        })
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            added = await self.service(session).add_files([
                ("music.zip", packed),
                ("Loose Song.mp3", io.BytesIO(mp3())),
                ("readme.txt", io.BytesIO(b"x")),
                ("broken.zip", io.BytesIO(b"not a zip")),
            ])
        music, loose, text, broken = added
        self.assertEqual((len(music.created_ids), music.skipped, music.error), (4, 0, None))
        self.assertEqual((len(loose.created_ids), text.error, broken.error), (1, "unsupported", "archive"))
        songs = await self.songs(music.created_ids + loose.created_ids)
        titles: list[str] = []
        for song in songs.values():
            titles.append(song.title)
            self.assertEqual(song.status, SongStatus.TAG_PENDING)
        # The untagged one is named after its file; the same name twice gets a number
        expected: list[str] = ["01 Tagged (2)", "Loose Song", "Never Gonna Give You Up", "Tagged title", "escape"]
        self.assertEqual(sorted(titles), expected)
        self.assertEqual(sorted(self.tags.pushed), sorted(music.created_ids + loose.created_ids))
        storage = get_storage()
        for song_id in self.tags.pushed:
            self.assertIsNotNone(storage.inbox_file(song_id))
        # The scratch folders are gone and nothing was written out of them
        leftovers: list[str] = []
        for path in storage.inbox.iterdir():
            if path.is_dir():
                leftovers.append(path.name)
        self.assertEqual(leftovers, [])
        self.assertFalse((Path(_TEMP.name) / "escape.mp3").exists())
