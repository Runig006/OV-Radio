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
from ov_radio.models import Artist, ArtistSong, Genre, GenreSong, Permission, Song, SongStatus, User  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.utils.text_fold import fold  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_previous_database_url: str = ""

# Artist, title, year, genre: the names with typographic dashes, apostrophes and accents are the ones the library has
SONGS: list[tuple[str, str, int | None, str | None]] = [
    ("blink\u2010182", "All the Small Things", 1999, "Punk"),
    ("Guns N\u2019 Roses", "Sweet Child O' Mine", 1987, "Rock"),
    ("Ti\u00ebsto", "Adagio", None, "Dance"),
    ("M\u00e1go de Oz", "Molinos de viento", 1996, None),
    ("L\u00e8poka", "Alma", 2000, "Pop"),
    ("Ti\u00ebsto", "\u00c1ngel", 2004, "Dance"),
    ("Guns N\u2019 Roses", "i miss u", None, None),
    ("L\u00e8poka", "Xanandra", 2003, None),
]
# What the user types, the artist it must find and a song of that artist it must find too
TYPED: list[tuple[str, str, str]] = [
    ("blink-182", "blink\u2010182", "All the Small Things"),
    ("guns n' roses", "Guns N\u2019 Roses", "Sweet Child O' Mine"),
    ("tiesto", "Ti\u00ebsto", "Adagio"),
    ("mago de oz", "M\u00e1go de Oz", "Molinos de viento"),
    ("lepoka", "L\u00e8poka", "Alma"),
]
GENRES: list[str] = ["Punk", "Rock", "Dance", "Pop"]


async def seed() -> None:
    # The artists, genres and songs above, through the same models the app writes
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine) as session:
            artist_ids: dict[str, int] = {}
            genre_ids: dict[str, int] = {}
            for name in GENRES:
                genre = Genre(name=name)
                session.add(genre)
                await session.flush()
                genre_ids[name] = genre.id
            for artist_name, title, year, genre_name in SONGS:
                if artist_name not in artist_ids:
                    artist = Artist(name=artist_name)
                    session.add(artist)
                    await session.flush()
                    artist_ids[artist_name] = artist.id
                song = Song(title=title, status=SongStatus.READY, year=year)
                session.add(song)
                await session.flush()
                session.add(ArtistSong(song_id=song.id, artist_id=artist_ids[artist_name], sort=0))
                if genre_name is not None:
                    session.add(GenreSong(song_id=song.id, genre_id=genre_ids[genre_name], sort=0))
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

    def current_viewer() -> User:
        return viewer

    app.dependency_overrides[current_user] = current_viewer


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


class FoldedSearchTest(unittest.TestCase):

    def listing(self, path: str, params: dict) -> dict:
        # One request of a list: the whole list in one page, with the params given
        response = asyncio.run(request(path, {"limit": 500, **params}))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_fold_of_the_names(self) -> None:
        # Typographic marks become the plain ones, accents and case go, and the result is what a keyboard types
        self.assertEqual(fold("blink\u2010182"), "blink-182")
        self.assertEqual(fold("Guns N\u2019 Roses"), "guns n' roses")
        self.assertEqual(fold("Ti\u00ebsto"), "tiesto")
        self.assertEqual(fold("M\u00e1go de Oz"), "mago de oz")
        self.assertEqual(fold("L\u00e8poka"), "lepoka")
        self.assertEqual(fold("\u00c1ngel"), "angel")
        self.assertEqual(fold("  a\u00a0 \u2014  b  "), "a - b")
        self.assertEqual(fold(None), "")

    def test_search_finds_the_typed_text(self) -> None:
        # Typed without the typographic marks or the accents, each artist and one of its songs are found
        for typed, artist_name, title in TYPED:
            artists = self.listing("/api/artists", {"search": typed})["data"]
            self.assertIn(artist_name, [row["name"] for row in artists], typed)
            songs = self.listing("/api/songs", {"search": typed})["data"]
            self.assertIn(title, [row["title"] for row in songs], typed)

    def test_titles_sort_without_accents_or_case(self) -> None:
        # By the folded title: "Alma" and "Ángel" come before "i miss u", and "Xanandra" is last of them
        titles = [row["title"] for row in self.listing("/api/songs", {"sort": "title", "direction": "asc"})["data"]]
        self.assertEqual(titles, sorted(titles, key=fold))
        wanted: list[str] = []
        for title in titles:
            if title in ("Alma", "\u00c1ngel", "i miss u", "Xanandra"):
                wanted.append(title)
        self.assertEqual(wanted, ["Alma", "\u00c1ngel", "i miss u", "Xanandra"])

    def test_without_genre_and_without_year(self) -> None:
        # The songs with no genre link, and the songs with no year: only those come back
        no_genre = self.listing("/api/songs", {"without_genre": True})["data"]
        self.assertEqual(
            {row["title"] for row in no_genre}, {"Molinos de viento", "i miss u", "Xanandra"})
        no_year = self.listing("/api/songs", {"without_year": True})["data"]
        self.assertEqual({row["title"] for row in no_year}, {"Adagio", "i miss u"})


if __name__ == "__main__":
    unittest.main()
