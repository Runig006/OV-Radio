import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings, unless another
# test module did already: setUpModule points DATABASE_URL and STORAGE_DIR to this one while its tests run.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from PIL import Image  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import Album, Artist, Permission, User  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_previous_database_url: str = ""
_previous_storage_dir: str = ""
# One artist and one album, made in setUpModule; the tests change their pictures
ARTIST_ID: int = 0
ALBUM_ID: int = 0


async def seed() -> tuple[int, int]:
    # The artist and the album, through the same models the app writes
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine) as session:
            artist = Artist(name="Manual artist")
            session.add(artist)
            await session.flush()
            album = Album(name="Manual album", artist_id=artist.id)
            session.add(album)
            await session.flush()
            # The ids are read before the commit: after it the rows expire and cannot be read in async code
            ids: tuple[int, int] = (artist.id, album.id)
            await session.commit()
            return ids
    finally:
        await engine.dispose()


def setUpModule() -> None:
    # The real migrations, then the data, then the app with a user that may manage the library, on this database only
    global _previous_database_url, _previous_storage_dir, ARTIST_ID, ALBUM_ID
    _previous_database_url = os.environ["DATABASE_URL"]
    _previous_storage_dir = os.environ["STORAGE_DIR"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = _TEMP.name
    get_settings.cache_clear()
    get_storage.cache_clear()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    ARTIST_ID, ALBUM_ID = asyncio.run(seed())
    manager = User(id=1, name="manager", password="", permissions=[Permission.LIBRARY_MANAGE.value])
    app.dependency_overrides[current_user] = lambda: manager


def tearDownModule() -> None:
    # The other test modules get their own database and storage back
    app.dependency_overrides.clear()
    os.environ["DATABASE_URL"] = _previous_database_url
    os.environ["STORAGE_DIR"] = _previous_storage_dir
    get_settings.cache_clear()
    get_storage.cache_clear()
    _TEMP.cleanup()


def serve_with_state(engine: object) -> object:
    # The lifespan is not run by the test transport, so the state it would set is given to each request
    state: dict = {
        "engine": engine,
        "events": EventHub(present_event),
        "workers": SimpleNamespace(place=None),
    }

    async def wrapped(scope, receive, send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(state)
        await app(scope, receive, send)

    return wrapped


async def upload(path: str, name: str, data: bytes, content_type: str) -> httpx.Response:
    # One PUT of a multipart form with the field file, through the app on its own engine
    engine = create_database_engine(DATABASE_URL)
    try:
        transport = httpx.ASGITransport(app=serve_with_state(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.put(path, files={"file": (name, data, content_type)})
    finally:
        await engine.dispose()


async def stored(model: type, row_id: int, field: str) -> str | None:
    # One column of a row as it is saved now
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            row = await session.get(model, row_id)
            return getattr(row, field)
    finally:
        await engine.dispose()


def png() -> bytes:
    # A small red picture, made in memory
    output = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(output, format="PNG")
    return output.getvalue()


class ManualPicturesTest(unittest.TestCase):

    def test_artist_picture_becomes_the_main_one(self) -> None:
        response = asyncio.run(upload(
            "/api/artists/{}/image".format(ARTIST_ID), "picture.png", png(), "image/png",
        ))
        self.assertEqual(response.status_code, 200, response.text)
        image: str | None = asyncio.run(stored(Artist, ARTIST_ID, "image"))
        self.assertIsNotNone(image)
        self.assertTrue((get_storage().artist_folder(ARTIST_ID) / image).is_file())
        self.assertTrue(response.json()["image"].endswith("/" + image))

    def test_album_cover_is_a_jpeg_in_the_covers_folder(self) -> None:
        response = asyncio.run(upload(
            "/api/albums/{}/cover".format(ALBUM_ID), "cover.png", png(), "image/png",
        ))
        self.assertEqual(response.status_code, 200, response.text)
        cover: str | None = asyncio.run(stored(Album, ALBUM_ID, "cover"))
        self.assertIsNotNone(cover)
        self.assertTrue(cover.endswith(".jpg"))
        path: Path = get_storage().album_covers / cover
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes()[:3], b"\xff\xd8\xff")

    def test_a_text_file_is_not_a_picture(self) -> None:
        before: str | None = asyncio.run(stored(Artist, ARTIST_ID, "image"))
        response = asyncio.run(upload(
            "/api/artists/{}/image".format(ARTIST_ID), "notes.txt", b"not a picture", "text/plain",
        ))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["errors"], {"file": "not_image"})
        self.assertEqual(asyncio.run(stored(Artist, ARTIST_ID, "image")), before)

    def test_unknown_ids_are_not_found(self) -> None:
        artist = asyncio.run(upload("/api/artists/999999/image", "picture.png", png(), "image/png"))
        album = asyncio.run(upload("/api/albums/999999/cover", "cover.png", png(), "image/png"))
        self.assertEqual(artist.status_code, 404, artist.text)
        self.assertEqual(album.status_code, 404, album.text)


if __name__ == "__main__":
    unittest.main()
