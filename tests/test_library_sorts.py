import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings, unless another
# test module did already: setUpModule points DATABASE_URL to this one while its tests run.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import Album, Artist, ArtistSong, Permission, Song, SongStatus, User  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_previous_database_url: str = ""

# Artists with their credited songs. "echo" and "charlie" tie on songs, so the name breaks the tie.
ARTISTS = [("bravo", 3), ("Alpha", 1), ("charlie", 2), ("Delta", 0), ("echo", 2)]
# Albums by their artist with their songs. "Ray" and "Tie" tie on songs, so the id breaks the tie. "Mirror" has no
# song and is listed all the same, with 0 songs
ALBUMS = [("Kind of Blue", "bravo", 3), ("abbey", "Alpha", 1), ("Ray", "charlie", 2), ("Tie", "echo", 2),
          ("Mirror", "Delta", 0)]


async def seed() -> None:
    # Every artist and album of the tables above, through the same models the app writes
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine) as session:
            artist_ids: dict[str, int] = {}
            for name, song_count in ARTISTS:
                artist = Artist(name=name)
                session.add(artist)
                await session.flush()
                artist_ids[name] = artist.id
                for number in range(song_count):
                    song = Song(title="{} {}".format(name, number), status=SongStatus.READY)
                    session.add(song)
                    await session.flush()
                    session.add(ArtistSong(song_id=song.id, artist_id=artist.id, sort=0))
            for title, artist_name, song_count in ALBUMS:
                album = Album(name=title, artist_id=artist_ids[artist_name])
                session.add(album)
                await session.flush()
                for number in range(song_count):
                    session.add(Song(title="{} {}".format(title, number), status=SongStatus.READY, album_id=album.id))
            await session.commit()
    finally:
        await engine.dispose()


def setUpModule() -> None:
    # The real migrations, then the data, then the app with a user that may view the library, on this database only
    global _previous_database_url
    _previous_database_url = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    get_settings.cache_clear()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    asyncio.run(seed())
    viewer = User(id=1, name="viewer", password="", permissions=[Permission.LIBRARY_VIEW.value])
    app.dependency_overrides[current_user] = lambda: viewer


def tearDownModule() -> None:
    # The other test modules get their own database back
    app.dependency_overrides.clear()
    os.environ["DATABASE_URL"] = _previous_database_url
    get_settings.cache_clear()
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


async def request(path: str, params: dict | None = None) -> httpx.Response:
    # Through the app, on its own engine: the event loop of each call is its own. With params, a QUERY on the list
    engine = create_database_engine(DATABASE_URL)
    try:
        transport = httpx.ASGITransport(app=serve_with_state(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            if params is None:
                return await client.get(path)
            return await client.request("QUERY", path, json=params)
    finally:
        await engine.dispose()


class LibrarySortTest(unittest.TestCase):

    def listing(self, path: str, sort: str, direction: str) -> dict:
        # One request of the grid: the whole list in one page, asked with the sort and direction the front sends
        response = asyncio.run(request(path, {"sort": sort, "direction": direction, "limit": 500}))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_artists_by_name(self) -> None:
        body = self.listing("/api/artists", "name", "asc")
        self.assertEqual([row["name"] for row in body["data"]], ["Alpha", "bravo", "charlie", "Delta", "echo"])
        self.assertEqual(body["meta"]["total"], 5)
        body = self.listing("/api/artists", "name", "desc")
        self.assertEqual([row["name"] for row in body["data"]], ["echo", "Delta", "charlie", "bravo", "Alpha"])

    def test_artists_by_song_count(self) -> None:
        body = self.listing("/api/artists", "song_count", "asc")
        self.assertEqual([row["name"] for row in body["data"]], ["Delta", "Alpha", "charlie", "echo", "bravo"])
        self.assertEqual([row["song_count"] for row in body["data"]], [0, 1, 2, 2, 3])
        body = self.listing("/api/artists", "song_count", "desc")
        self.assertEqual([row["name"] for row in body["data"]], ["bravo", "echo", "charlie", "Alpha", "Delta"])

    def test_albums_by_name(self) -> None:
        body = self.listing("/api/albums", "name", "asc")
        self.assertEqual(
            [row["name"] for row in body["data"]], ["abbey", "Kind of Blue", "Mirror", "Ray", "Tie"])
        self.assertEqual(body["meta"]["total"], 5)
        body = self.listing("/api/albums", "name", "desc")
        self.assertEqual(
            [row["name"] for row in body["data"]], ["Tie", "Ray", "Mirror", "Kind of Blue", "abbey"])

    def test_albums_by_song_count(self) -> None:
        body = self.listing("/api/albums", "song_count", "asc")
        self.assertEqual([row["name"] for row in body["data"]], ["Mirror", "abbey", "Ray", "Tie", "Kind of Blue"])
        self.assertEqual([row["song_count"] for row in body["data"]], [0, 1, 2, 2, 3])
        body = self.listing("/api/albums", "song_count", "desc")
        self.assertEqual([row["name"] for row in body["data"]], ["Kind of Blue", "Tie", "Ray", "abbey", "Mirror"])

    def test_ids_narrow_the_list_and_show_is_the_same_row(self) -> None:
        # One endpoint for both: the list asked by id gives the rows the front lacks, the detail is that list of one
        for path in ("/api/artists", "/api/albums", "/api/songs"):
            everything = self.listing(path, "name" if path != "/api/songs" else "title", "asc")["data"]
            wanted = [everything[1]["id"], everything[0]["id"]]
            response = asyncio.run(request(path, {"ids": wanted, "limit": 500}))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(sorted(row["id"] for row in response.json()["data"]), sorted(wanted))
            self.assertEqual(response.json()["meta"]["total"], 2)
            detail = asyncio.run(request("{}/{}".format(path, wanted[0])))
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json(), everything[1])
            self.assertEqual(asyncio.run(request("{}/{}".format(path, 999999))).status_code, 404)

    def test_groups_share_one_shape(self) -> None:
        # Artists, albums and genres: the same fields, what only one kind has goes in extras
        artist = self.listing("/api/artists", "name", "asc")["data"][0]
        album = self.listing("/api/albums", "name", "asc")["data"][0]
        self.assertEqual(set(artist), set(album))
        self.assertIn("image", artist)
        self.assertEqual(set(artist["extras"]), {"album_count"})
        self.assertEqual(set(album["extras"]), {"artist_id", "year"})

    def test_unknown_sort_is_refused(self) -> None:
        # The enum of the API: anything else is a validation error, not a silent default
        response = asyncio.run(request("/api/artists", {"sort": "random"}))
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
