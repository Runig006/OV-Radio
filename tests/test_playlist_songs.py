import asyncio
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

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
from sqlmodel import col, select  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.authorization import current_user  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.results import Download, PlaylistSync  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.ingest.playlist_syncer import PlaylistSyncer  # noqa: E402
from ov_radio.models import Permission, Playlist, PlaylistSong, Song, SongOrigin, SongStatus, User  # noqa: E402
from ov_radio.modules import Modules  # noqa: E402
from ov_radio.modules.source.youtube.youtube_downloader import YoutubeDownloader  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OWNER_ID = 1
OTHER_ID = 2
# The id of the playlist source the tests give their playlists; its songs are youtube videos yt-a and yt-b
SOURCE_ID = "source-1"
_previous_database_url: str = ""


class SyncWorkerFake:
    # The sync worker of the app without its thread: what it is asked to sync is only listed
    def __init__(self) -> None:
        self.pushed: list[int] = []

    def push(self, item_id: int) -> None:
        self.pushed.append(item_id)

    def reschedule(self) -> None:
        pass


class YoutubeFake:
    # A youtube downloader that lists two videos, without the network
    NAME = "youtube"

    async def list_downloads(self, kind: str, reference: str) -> list[Download]:
        downloads: list[Download] = []
        for external_id in ["yt-a", "yt-b"]:
            downloads.append(Download(provider=self.NAME, external_id=external_id, title=external_id,
                                      url="https://fake/" + external_id))
        return downloads


SYNC_WORKER = SyncWorkerFake()


def make_song(title: str, expires_at: datetime | None = None, external_id: str | None = None) -> Song:
    song = Song(title=title, status=SongStatus.READY, expires_at=expires_at)
    if external_id is not None:
        song.sync_external_id("youtube", external_id)
    return song


async def insert(rows: list) -> None:
    # Saved in one commit; the ids are set on the rows and stay readable after it
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            for row in rows:
                session.add(row)
            await session.commit()
    finally:
        await engine.dispose()


async def query(statement: object) -> list:
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return list((await session.exec(statement)).all())
    finally:
        await engine.dispose()


def entries_of(playlist_id: int) -> list[PlaylistSong]:
    # In playlist order, read from the database
    statement = (
        select(PlaylistSong)
        .where(col(PlaylistSong.playlist_id) == playlist_id)
        .order_by(col(PlaylistSong.sort), col(PlaylistSong.id))
    )
    return asyncio.run(query(statement))


def playlist_row(playlist_id: int) -> Playlist:
    return asyncio.run(query(select(Playlist).where(col(Playlist.id) == playlist_id)))[0]


def song_row(song_id: int) -> Song:
    return asyncio.run(query(select(Song).where(col(Song.id) == song_id)))[0]


async def list_source(source: dict) -> tuple[list[int], int]:
    # The songs of a playlist source, as the syncer lists them: the songs found and the items left out
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine) as session:
            result = PlaylistSync()
            with mock.patch.object(Modules, "get_sources", return_value=[YoutubeFake()]):
                songs: list[Song] = await PlaylistSyncer(session, EventHub(present_event))._list_source(
                    source, result, SongOrigin.PLAYLIST, None,
                )
            song_ids: list[int] = []
            for song in songs:
                song_ids.append(song.id)
            return song_ids, result.skipped
    finally:
        await engine.dispose()


def as_user(user_id: int) -> None:
    # The logged in user of the requests that follow: one that may manage playlists
    async def logged_in() -> User:
        return User(id=user_id, name="user", password="", permissions=[Permission.PLAYLISTS_MANAGE.value])

    app.dependency_overrides[current_user] = logged_in


async def call(method: str, path: str, user_id: int, body: dict | None = None) -> httpx.Response:
    # Through the app as user_id, on its own engine; the workers are the fakes of this module
    as_user(user_id)
    engine = create_database_engine(DATABASE_URL)
    state: dict = {
        "engine": engine,
        "events": EventHub(present_event),
        "workers": SimpleNamespace(place=None, sync=SYNC_WORKER),
    }

    async def wrapped(scope, receive, send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(state)
        await app(scope, receive, send)

    try:
        transport = httpx.ASGITransport(app=wrapped)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, json=body)
    finally:
        await engine.dispose()


def setUpModule() -> None:
    # The real migrations, then the two users, then the tests; on this database only
    global _previous_database_url
    _previous_database_url = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    get_settings.cache_clear()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    asyncio.run(insert([
        User(id=OWNER_ID, name="owner", password="", permissions=[Permission.PLAYLISTS_MANAGE.value]),
        User(id=OTHER_ID, name="other", password="", permissions=[Permission.PLAYLISTS_MANAGE.value]),
    ]))


def tearDownModule() -> None:
    # The other test modules get their own database back
    app.dependency_overrides.clear()
    os.environ["DATABASE_URL"] = _previous_database_url
    get_settings.cache_clear()
    _TEMP.cleanup()


class PlaylistSongsTest(unittest.TestCase):

    def test_add_skips_songs_already_there_and_appends_the_rest(self) -> None:
        first, second = make_song("first"), make_song("second")
        playlist = Playlist(user_id=OWNER_ID, name="by hand")
        asyncio.run(insert([first, second, playlist]))
        asyncio.run(insert([PlaylistSong(playlist_id=playlist.id, song_id=first.id, sort=0)]))
        response = asyncio.run(call("POST", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                    {"song_ids": [first.id, second.id]}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"added": 1, "skipped": 1})
        entries = entries_of(playlist.id)
        self.assertEqual([entry.song_id for entry in entries], [first.id, second.id])
        self.assertEqual([entry.source_id for entry in entries], [None, None])

    def test_temporary_song_added_to_permanent_playlist_stays_for_good(self) -> None:
        temporary = make_song("temporary", expires_at=datetime(2099, 1, 1, tzinfo=UTC))
        playlist = Playlist(user_id=OWNER_ID, name="permanent")
        asyncio.run(insert([temporary, playlist]))
        response = asyncio.run(call("POST", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                    {"song_ids": [temporary.id]}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(song_row(temporary.id).expires_at)

    def test_another_users_playlist_is_forbidden(self) -> None:
        song = make_song("song")
        playlist = Playlist(user_id=OTHER_ID, name="theirs", public=True)
        asyncio.run(insert([song, playlist]))
        response = asyncio.run(call("POST", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                    {"song_ids": [song.id]}))
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(entries_of(playlist.id), [])

    def test_unknown_song_is_422(self) -> None:
        song = make_song("song")
        playlist = Playlist(user_id=OWNER_ID, name="by hand")
        asyncio.run(insert([song, playlist]))
        response = asyncio.run(call("POST", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                    {"song_ids": [song.id, 999999]}))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("song_ids.1", response.text)
        self.assertEqual(entries_of(playlist.id), [])

    def test_removing_a_hand_added_entry_keeps_the_song(self) -> None:
        song = make_song("song")
        playlist = Playlist(user_id=OWNER_ID, name="by hand")
        asyncio.run(insert([song, playlist]))
        asyncio.run(insert([PlaylistSong(playlist_id=playlist.id, song_id=song.id, sort=0)]))
        response = asyncio.run(call("DELETE", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                    {"song_ids": [song.id]}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"removed": 1})
        self.assertEqual(entries_of(playlist.id), [])
        self.assertEqual(song_row(song.id).id, song.id)

    def test_removing_a_sourced_entry_keeps_it_out_of_the_source(self) -> None:
        source = {"id": SOURCE_ID, "type": "youtube", "kind": "playlist", "reference": "PLsourced",
                  "sync_removals": True}
        playlist = Playlist(user_id=OWNER_ID, name="sourced", sources=[source])
        first = make_song("first", external_id="yt-a")
        second = make_song("second", external_id="yt-b")
        asyncio.run(insert([first, second, playlist]))
        asyncio.run(insert([
            PlaylistSong(playlist_id=playlist.id, song_id=first.id, sort=0, source_id=SOURCE_ID),
            PlaylistSong(playlist_id=playlist.id, song_id=second.id, sort=1, source_id=SOURCE_ID),
        ]))
        with mock.patch.object(Modules, "get_sources", return_value=[YoutubeFake()]):
            response = asyncio.run(call("DELETE", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                        {"song_ids": [first.id]}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"removed": 1})
        stored: Playlist = playlist_row(playlist.id)
        self.assertEqual(stored.sources[0]["excluded"], ["yt-a"])
        self.assertEqual([entry.song_id for entry in entries_of(playlist.id)], [second.id])
        listed_ids, skipped = asyncio.run(list_source(stored.sources[0]))
        self.assertEqual(listed_ids, [second.id])
        self.assertEqual(skipped, 0)

    def test_removing_a_sourced_entry_without_provider_id_still_removes_it(self) -> None:
        source = {"id": SOURCE_ID, "type": "youtube", "kind": "playlist", "reference": "PLsourced",
                  "sync_removals": True}
        playlist = Playlist(user_id=OWNER_ID, name="sourced", sources=[source])
        bare = make_song("bare")
        asyncio.run(insert([bare, playlist]))
        asyncio.run(insert([PlaylistSong(playlist_id=playlist.id, song_id=bare.id, sort=0, source_id=SOURCE_ID)]))
        with mock.patch.object(Modules, "get_sources", return_value=[YoutubeFake()]):
            response = asyncio.run(call("DELETE", "/api/playlists/{}/songs".format(playlist.id), OWNER_ID,
                                        {"song_ids": [bare.id]}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"removed": 1})
        self.assertEqual(entries_of(playlist.id), [])
        stored: Playlist = playlist_row(playlist.id)
        self.assertNotIn("excluded", stored.sources[0])

    def test_saving_the_playlist_keeps_excluded_items(self) -> None:
        source = {"id": SOURCE_ID, "type": "youtube", "kind": "playlist", "reference": "PLsourced",
                  "sync_removals": True, "excluded": ["yt-a"]}
        playlist = Playlist(user_id=OWNER_ID, name="sourced", sources=[source])
        asyncio.run(insert([playlist]))
        body = {
            "name": "sourced",
            "public": False,
            "sync_interval_hours": None,
            "expires_at": None,
            "sources": [{"id": SOURCE_ID, "reference": "https://www.youtube.com/playlist?list=PLsourcedplaylist01",
                         "sync_removals": True}],
            "removed_sources": {},
        }
        # The link is checked by the sources: YouTube, which is the only one here
        with mock.patch.object(Modules, "get_sources", return_value=[YoutubeDownloader()]):
            response = asyncio.run(call("PUT", "/api/playlists/{}".format(playlist.id), OWNER_ID, body))
        self.assertEqual(response.status_code, 200, response.text)
        stored: Playlist = playlist_row(playlist.id)
        self.assertEqual(stored.sources[0]["id"], SOURCE_ID)
        self.assertEqual(stored.sources[0]["excluded"], ["yt-a"])


if __name__ == "__main__":
    unittest.main()
