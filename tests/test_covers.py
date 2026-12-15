import hashlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from mutagen.id3 import APIC, ID3  # noqa: E402
from PIL import Image  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.subsonic_id import SubsonicId  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.ingest.song_placer import SongPlacer  # noqa: E402
from ov_radio.models import Album, Artist, Song, SongStatus  # noqa: E402
from ov_radio.repositories import SongRepository  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import Storage, get_storage  # noqa: E402
from ov_radio.subsonic.subsonic_library import SubsonicLibrary  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ["DATABASE_URL"]
# Ten silent MPEG frames of 128 kbps: the audio of every test mp3
MP3_FRAMES = b"\xff\xfb\x90\x00" + bytes(413)


def jpeg(color: tuple[int, int, int]) -> bytes:
    # A real JPEG of 8 by 8 pixels in one colour
    output = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(output, format="JPEG")
    return output.getvalue()


def make_mp3(path: Path, picture: bytes | None) -> None:
    # An mp3 whose front cover is the picture, or one with no picture at all
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MP3_FRAMES * 10)
    tags = ID3()
    if picture is not None:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=picture))
    tags.save(str(path))


def use_test_settings() -> None:
    # The app reads its settings once; the other test modules change these variables too, so this one sets them back
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = _TEMP.name
    get_settings.cache_clear()
    get_storage.cache_clear()


async def http_get(path: str) -> httpx.Response:
    # A plain GET through the app, without a session: the test transport does not run the lifespan
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


class CoversTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        use_test_settings()
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            for table in reversed(SQLModel.metadata.sorted_tables):
                await connection.execute(table.delete())
        self.storage: Storage = get_storage()

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    async def album(self, name: str) -> int:
        async with self.session() as session:
            artist = Artist(name=name + " band")
            session.add(artist)
            await session.flush()
            album = Album(name=name, artist_id=artist.id)
            session.add(album)
            await session.commit()
            return album.id

    async def place(self, title: str, picture: bytes | None, album_id: int | None = None) -> int:
        # A song saved and waiting for the placer, its file in the inbox; the placer makes it READY with its picture
        async with self.session() as session:
            song = Song(title=title, status=SongStatus.PLACE_PENDING, album_id=album_id)
            session.add(song)
            await session.commit()
            song_id: int = song.id
        make_mp3(self.storage.inbox_path(song_id, ".mp3"), picture)
        async with self.session() as session:
            placer = SongPlacer(session, EventHub(present_event), SimpleNamespace(push=lambda item_id: None))
            await placer.place([song_id])
        return song_id

    async def song(self, song_id: int) -> Song:
        async with self.session() as session:
            return await SongRepository(session).find_with_relations(song_id)

    async def test_single_keeps_its_own_picture_by_name(self) -> None:
        picture = jpeg((10, 20, 30))
        song: Song = await self.song(await self.place("Single", picture))
        self.assertEqual(song.status, SongStatus.READY)
        self.assertEqual(song.cover, self.name_of(picture))
        self.assertEqual((self.storage.song_covers / song.cover).read_bytes(), picture)
        self.assertEqual(Storage.song_cover_url(song.cover), "/media/covers/songs/" + song.cover)
        self.assertEqual(list(self.storage.media.rglob("*.tmp")), [])

    async def test_album_takes_the_first_picture_and_songs_only_keep_a_different_one(self) -> None:
        shared = jpeg((40, 50, 60))
        other = jpeg((200, 10, 10))
        album_id: int = await self.album("Album")
        first: Song = await self.song(await self.place("One", shared, album_id))
        second: Song = await self.song(await self.place("Two", shared, album_id))
        third: Song = await self.song(await self.place("Three", other, album_id))
        self.assertEqual(first.album.cover, self.name_of(shared))
        self.assertTrue((self.storage.album_covers / self.name_of(shared)).is_file())
        # The album's picture is never stored twice: the songs that have it show the album's
        self.assertIsNone(first.cover)
        self.assertIsNone(second.cover)
        self.assertFalse((self.storage.song_covers / self.name_of(shared)).exists())
        self.assertEqual(third.cover, self.name_of(other))
        self.assertTrue((self.storage.song_covers / self.name_of(other)).is_file())

    async def test_song_without_a_picture_has_none(self) -> None:
        song: Song = await self.song(await self.place("Bare", None))
        self.assertEqual(song.status, SongStatus.READY)
        self.assertIsNone(song.cover)
        self.assertIsNone(Storage.song_cover_url(song.cover))

    async def test_media_is_public_static_files(self) -> None:
        picture = jpeg((70, 80, 90))
        name: str = (await self.song(await self.place("Public", picture))).cover
        response = await http_get("/media/covers/songs/" + name)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, picture)
        self.assertIn("immutable", response.headers["cache-control"])
        self.assertEqual((await http_get("/media/covers/songs/missing.jpg")).status_code, 404)

    async def test_old_picture_endpoints_are_gone(self) -> None:
        for path in ("/api/songs/1/cover", "/api/albums/1/cover", "/api/artists/1/image", "/api/years"):
            self.assertIn((await http_get(path)).status_code, (401, 404, 405), path)

    async def test_subsonic_cover_art_is_the_stored_file(self) -> None:
        shared = jpeg((1, 2, 3))
        own = jpeg((3, 2, 1))
        album_id: int = await self.album("Subsonic album")
        plain_id: int = await self.place("Plain", shared, album_id)
        own_id: int = await self.place("Own", own, album_id)
        async with self.session() as session:
            album: Album = await session.get(Album, album_id)
            artist: Artist = await session.get(Artist, album.artist_id)
            artist.image = self.name_of(own)
            await session.commit()
            artist_id: int = artist.id
        folder: Path = self.storage.artist_folder(artist_id)
        folder.mkdir(parents=True)
        (folder / self.name_of(own)).write_bytes(own)
        expected: dict[str, Path] = {
            SubsonicId.make(SubsonicId.SONG, plain_id): self.storage.album_covers / self.name_of(shared),
            SubsonicId.make(SubsonicId.SONG, own_id): self.storage.song_covers / self.name_of(own),
            SubsonicId.make(SubsonicId.ALBUM, album_id): self.storage.album_covers / self.name_of(shared),
            SubsonicId.make(SubsonicId.ARTIST, artist_id): folder / self.name_of(own),
        }
        for cover_id, path in expected.items():
            async with self.session() as session:
                found: Path | None = await SubsonicLibrary(session).cover(cover_id)
            self.assertEqual(found, path, cover_id)
            self.assertTrue(found.is_file())

    @staticmethod
    def name_of(picture: bytes) -> str:
        return hashlib.sha1(picture).hexdigest() + ".jpg"


class MigrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.previous: str = os.environ["DATABASE_URL"]
        self.database = Path(self.temp.name) / "migration.db"
        os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + self.database.as_posix()
        get_settings.cache_clear()
        self.config = Config(str(ROOT / "alembic.ini"))
        self.config.set_main_option("script_location", str(ROOT / "migrations"))

    def tearDown(self) -> None:
        os.environ["DATABASE_URL"] = self.previous
        get_settings.cache_clear()
        self.temp.cleanup()

    def columns(self, table: str) -> list[str]:
        connection = sqlite3.connect(self.database)
        try:
            return [row[1] for row in connection.execute("PRAGMA table_info({})".format(table))]
        finally:
            connection.close()

    def test_every_migration_upgrades_and_downgrades(self) -> None:
        command.upgrade(self.config, "head")
        self.assertIn("cover", self.columns("songs"))
        self.assertIn("image", self.columns("artists"))
        self.assertNotIn("image", self.columns("enrichments"))
        command.downgrade(self.config, "0009")
        self.assertNotIn("image", self.columns("artists"))
        self.assertIn("image", self.columns("enrichments"))
        command.downgrade(self.config, "base")
        self.assertNotIn("songs", self.tables())
        command.upgrade(self.config, "head")
        self.assertIn("image", self.columns("artists"))

    def tables(self) -> list[str]:
        connection = sqlite3.connect(self.database)
        try:
            return [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
