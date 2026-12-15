import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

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
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app import app  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.subsonic_id import SubsonicId  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import (  # noqa: E402
    Album,
    Artist,
    ArtistSong,
    Genre,
    GenreSong,
    Permission,
    Playlist,
    PlaylistSong,
    Song,
    SongStatus,
    User,
)
from ov_radio.services.api_key_service import ApiKeyService  # noqa: E402
from ov_radio.services.user_service import UserService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
XML_NAMESPACE = "{http://subsonic.org/restapi}"
OWNER_PASSWORD = "owner-password-1"
OTHER_PASSWORD = "other-password-1"
# The names as the library keeps them, with accents; the search tests type them without
MAGO = "Mägo de Oz"
TIESTO = "Tiësto"
# The bytes of every file of the catalog here: the ranges of stream are checked against them
CONTENT: bytes = bytes(range(256)) * 4
_previous_database_url: str = ""
_previous_storage_dir: str = ""
# The ids of the rows made in setUpModule, by the names the tests use
IDS: dict[str, int] = {}
# The key of the owner, made in setUpModule; it is only sent to the app, never printed
API_KEY: str = ""


async def call_app(method: str, path: str, query: dict[str, str] | None = None,
                   headers: dict[str, str] | None = None) -> httpx.Response:
    # Through the app, on its own engine: the event loop of each call is its own
    engine = create_database_engine(DATABASE_URL)
    state: dict = {
        "engine": engine,
        "events": EventHub(present_event),
        "workers": SimpleNamespace(place=None),
    }

    async def wrapped(scope, receive, send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(state)
        await app(scope, receive, send)

    try:
        transport = httpx.ASGITransport(app=wrapped)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, params=query, headers=headers)
    finally:
        await engine.dispose()


def rest(method: str, params: dict[str, str] | None = None, *, json_format: bool = True, key: bool = True,
         headers: dict[str, str] | None = None) -> httpx.Response:
    # One Subsonic call as a player makes it: with the API key unless key is False, as json unless json_format is False.
    # The params given are sent after these, so they can replace any of them
    query: dict[str, str] = {
        "v": "1.16.1",
        "c": "test",
    }
    if json_format:
        query["f"] = "json"
    if key:
        query["apiKey"] = API_KEY
    query.update(params or {})
    return asyncio.run(call_app("GET", "/rest/" + method, query, headers))


def song_id(name: str) -> str:
    return SubsonicId.make(SubsonicId.SONG, IDS[name])


def album_id(name: str) -> str:
    return SubsonicId.make(SubsonicId.ALBUM, IDS[name])


def artist_id(name: str) -> str:
    return SubsonicId.make(SubsonicId.ARTIST, IDS[name])


def playlist_id(name: str) -> str:
    return SubsonicId.make(SubsonicId.PLAYLIST, IDS[name])


async def seed() -> tuple[dict[str, int], str]:
    # The users, the library and the playlists of the tests, through the same models and services the app uses
    engine = create_database_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            owner: User = await UserService(session).create("owner", OWNER_PASSWORD, [Permission.PLAYLISTS_MANAGE])
            other: User = await UserService(session).create("other", OTHER_PASSWORD, [Permission.LIBRARY_VIEW])
            _, key = await ApiKeyService(session).create(owner, "test client")
            ids: dict[str, int] = {
                "owner": owner.id,
                "other": other.id,
            }
            magoo = Artist(name=MAGO)
            tiesto = Artist(name=TIESTO)
            session.add(magoo)
            session.add(tiesto)
            await session.flush()
            ids["magoo"] = magoo.id
            ids["tiesto"] = tiesto.id
            album = Album(name="Gaia", artist_id=magoo.id)
            session.add(album)
            await session.flush()
            ids["gaia"] = album.id
            rock = Genre(name="Rock")
            session.add(rock)
            await session.flush()
            # The songs in this order, so their ids grow in it; the FAILED one has no file
            songs: dict[str, Song] = {
                "molinos": Song(title="Molinos de viento", status=SongStatus.READY, file="music/Gaia/01 Molinos.mp3",
                                duration=300, track=1, album_id=album.id),
                "xanandra": Song(title="Xanandra", status=SongStatus.READY, file="music/Gaia/02 Xanandra.mp3",
                                 duration=200, track=2, album_id=album.id),
                "adagio": Song(title="Adagio", status=SongStatus.READY, file="music/Tiesto/Adagio.mp3",
                               duration=180),
                "ghost": Song(title="Ghost", status=SongStatus.FAILED, file=None),
            }
            for name, song in songs.items():
                session.add(song)
                await session.flush()
                ids[name] = song.id
            session.add(ArtistSong(song_id=ids["molinos"], artist_id=magoo.id, sort=0))
            session.add(ArtistSong(song_id=ids["xanandra"], artist_id=magoo.id, sort=0))
            session.add(ArtistSong(song_id=ids["adagio"], artist_id=tiesto.id, sort=0))
            session.add(ArtistSong(song_id=ids["ghost"], artist_id=tiesto.id, sort=0))
            session.add(GenreSong(song_id=ids["molinos"], genre_id=rock.id, sort=0))
            # The playlists: mine is private with its songs out of id order; another user's public one; and private one
            mine = Playlist(user_id=owner.id, name="Mine", public=False)
            shared = Playlist(user_id=other.id, name="Shared", public=True)
            secret = Playlist(user_id=other.id, name="Secret", public=False)
            for name, playlist in {"mine": mine, "shared": shared, "secret": secret}.items():
                session.add(playlist)
                await session.flush()
                ids[name] = playlist.id
            session.add(PlaylistSong(playlist_id=ids["mine"], song_id=ids["adagio"], sort=0))
            session.add(PlaylistSong(playlist_id=ids["mine"], song_id=ids["molinos"], sort=1))
            session.add(PlaylistSong(playlist_id=ids["shared"], song_id=ids["xanandra"], sort=0))
            session.add(PlaylistSong(playlist_id=ids["secret"], song_id=ids["molinos"], sort=0))
            await session.commit()
        # The files of the playable songs, where the storage keeps them
        storage = get_storage()
        for song in songs.values():
            if song.file is not None:
                path: Path = storage.path(song.file)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(CONTENT)
        return ids, key
    finally:
        await engine.dispose()


def setUpModule() -> None:
    # The real migrations, then the data, on this database and this storage only
    global _previous_database_url, _previous_storage_dir, IDS, API_KEY
    _previous_database_url = os.environ["DATABASE_URL"]
    _previous_storage_dir = os.environ["STORAGE_DIR"]
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = _TEMP.name
    get_settings.cache_clear()
    get_storage.cache_clear()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    IDS, API_KEY = asyncio.run(seed())


def tearDownModule() -> None:
    # The other test modules get their own settings and database back
    app.dependency_overrides.clear()
    os.environ["DATABASE_URL"] = _previous_database_url
    os.environ["STORAGE_DIR"] = _previous_storage_dir
    get_settings.cache_clear()
    get_storage.cache_clear()
    _TEMP.cleanup()


class SubsonicTest(unittest.TestCase):
    # The helpers of the test classes: every answer is HTTP 200, errors included, with status "failed" and a code

    def ok(self, response: httpx.Response) -> dict:
        # The subsonic-response of an answer that is ok
        self.assertEqual(response.status_code, 200, response.text)
        answer: dict = response.json()["subsonic-response"]
        self.assertEqual(answer["status"], "ok", response.text)
        return answer

    def assertFailed(self, response: httpx.Response, code: int) -> None:
        self.assertEqual(response.status_code, 200, response.text)
        answer: dict = response.json()["subsonic-response"]
        self.assertEqual(answer["status"], "failed", response.text)
        self.assertEqual(answer["error"]["code"], code, response.text)


class AuthTest(SubsonicTest):

    def test_ping_is_ok_with_the_api_key(self) -> None:
        self.ok(rest("ping"))

    def test_wrong_api_key_is_error_44(self) -> None:
        self.assertFailed(rest("ping", {"apiKey": "not-a-key"}), 44)

    def test_api_key_and_user_at_once_is_error_43(self) -> None:
        self.assertFailed(rest("ping", {"u": "owner"}), 43)

    def test_user_with_token_is_error_41(self) -> None:
        self.assertFailed(rest("ping", {"u": "owner", "t": "token", "s": "salt"}, key=False), 41)

    def test_user_with_plain_password_is_ok(self) -> None:
        self.ok(rest("ping", {"u": "owner", "p": OWNER_PASSWORD}, key=False))

    def test_user_with_encoded_password_is_ok(self) -> None:
        # enc: and the hex of the password, as the players send it
        encoded: str = "enc:" + OWNER_PASSWORD.encode("utf-8").hex()
        self.ok(rest("ping", {"u": "owner", "p": encoded}, key=False))

    def test_wrong_password_is_error_40(self) -> None:
        self.assertFailed(rest("ping", {"u": "owner", "p": "wrong-password"}, key=False), 40)

    def test_nothing_to_log_in_with_is_error_10(self) -> None:
        self.assertFailed(rest("ping", key=False), 10)

    def test_without_f_the_answer_is_xml(self) -> None:
        response: httpx.Response = rest("ping", json_format=False)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("application/xml"))
        root = ElementTree.fromstring(response.content)
        self.assertEqual(root.tag, XML_NAMESPACE + "subsonic-response")
        self.assertEqual(root.get("status"), "ok")

    def test_xml_error_has_status_failed_and_its_code(self) -> None:
        root = ElementTree.fromstring(rest("getSong", {"id": "so-999999"}, json_format=False).content)
        self.assertEqual(root.get("status"), "failed")
        self.assertEqual(root.find(XML_NAMESPACE + "error").get("code"), "70")


class PlaylistsTest(SubsonicTest):

    def test_get_playlists_gives_own_and_public_ones_only(self) -> None:
        answer: dict = self.ok(rest("getPlaylists"))
        by_name: dict[str, dict] = {}
        for playlist in answer["playlists"]["playlist"]:
            by_name[playlist["name"]] = playlist
        # The private one of the other user is not listed
        self.assertEqual(sorted(by_name), ["Mine", "Shared"])
        self.assertEqual(by_name["Mine"]["owner"], "owner")
        self.assertEqual(by_name["Mine"]["songCount"], 2)
        self.assertEqual(by_name["Mine"]["duration"], 480)
        self.assertFalse(by_name["Mine"]["public"])
        self.assertEqual(by_name["Shared"]["owner"], "other")
        self.assertEqual(by_name["Shared"]["songCount"], 1)
        self.assertEqual(by_name["Shared"]["duration"], 200)
        self.assertTrue(by_name["Shared"]["public"])

    def test_get_playlist_gives_its_songs_in_playlist_order(self) -> None:
        playlist: dict = self.ok(rest("getPlaylist", {"id": playlist_id("mine")}))["playlist"]
        self.assertEqual([entry["id"] for entry in playlist["entry"]], [song_id("adagio"), song_id("molinos")])
        self.assertEqual(playlist["songCount"], 2)
        self.assertEqual(playlist["duration"], 480)

    def test_public_playlist_of_another_user_can_be_read(self) -> None:
        playlist: dict = self.ok(rest("getPlaylist", {"id": playlist_id("shared")}))["playlist"]
        self.assertEqual([entry["id"] for entry in playlist["entry"]], [song_id("xanandra")])

    def test_private_playlist_of_another_user_is_error_70(self) -> None:
        self.assertFailed(rest("getPlaylist", {"id": playlist_id("secret")}), 70)


class SearchTest(SubsonicTest):

    def test_search3_with_empty_query_gives_the_whole_library(self) -> None:
        params: dict[str, str] = {
            "query": "",
            "artistCount": "500",
            "albumCount": "500",
            "songCount": "500",
        }
        result: dict = self.ok(rest("search3", params))["searchResult3"]
        self.assertEqual(sorted(artist["name"] for artist in result["artist"]), sorted([MAGO, TIESTO]))
        self.assertEqual([album["name"] for album in result["album"]], ["Gaia"])
        # The FAILED song is not there: only the three playable ones
        self.assertEqual(sorted(song["title"] for song in result["song"]),
                         sorted(["Molinos de viento", "Xanandra", "Adagio"]))

    def test_search3_finds_names_typed_without_their_accents(self) -> None:
        artists: list[dict] = self.ok(rest("search3", {"query": "mago de oz"}))["searchResult3"]["artist"]
        self.assertEqual([artist["name"] for artist in artists], [MAGO])
        artists = self.ok(rest("search3", {"query": "tiesto"}))["searchResult3"]["artist"]
        self.assertEqual([artist["name"] for artist in artists], [TIESTO])

    def test_search2_finds_the_songs_of_the_text(self) -> None:
        result: dict = self.ok(rest("search2", {"query": "molinos"}))["searchResult2"]
        self.assertEqual([song["id"] for song in result["song"]], [song_id("molinos")])


class BrowsingTest(SubsonicTest):

    def test_get_artists_indexes_both_artists_by_letter(self) -> None:
        artists: dict = self.ok(rest("getArtists"))["artists"]
        self.assertEqual([index["name"] for index in artists["index"]], ["M", "T"])
        ids: list[str] = []
        for index in artists["index"]:
            for artist in index["artist"]:
                ids.append(artist["id"])
        self.assertEqual(sorted(ids), sorted([artist_id("magoo"), artist_id("tiesto")]))

    def test_get_artist_has_its_album_and_the_count(self) -> None:
        artist: dict = self.ok(rest("getArtist", {"id": artist_id("magoo")}))["artist"]
        self.assertEqual(artist["name"], MAGO)
        self.assertEqual(artist["albumCount"], 1)
        self.assertEqual([album["id"] for album in artist["album"]], [album_id("gaia")])

    def test_get_artist_with_only_a_single_has_no_album(self) -> None:
        artist: dict = self.ok(rest("getArtist", {"id": artist_id("tiesto")}))["artist"]
        self.assertEqual(artist["albumCount"], 0)

    def test_get_album_gives_its_two_songs_in_track_order(self) -> None:
        album: dict = self.ok(rest("getAlbum", {"id": album_id("gaia")}))["album"]
        self.assertEqual(album["songCount"], 2)
        self.assertEqual(album["duration"], 500)
        self.assertEqual([song["id"] for song in album["song"]], [song_id("molinos"), song_id("xanandra")])

    def test_get_song_of_an_album_song_has_its_album_id(self) -> None:
        song: dict = self.ok(rest("getSong", {"id": song_id("molinos")}))["song"]
        self.assertEqual(song["albumId"], album_id("gaia"))
        self.assertEqual(song["genre"], "Rock")

    def test_get_song_of_a_single_has_no_album_id(self) -> None:
        song: dict = self.ok(rest("getSong", {"id": song_id("adagio")}))["song"]
        self.assertNotIn("albumId", song)
        self.assertNotIn("album", song)

    def test_get_song_of_a_failed_song_is_error_70(self) -> None:
        self.assertFailed(rest("getSong", {"id": song_id("ghost")}), 70)

    def test_album_list_alphabetical_and_by_genre(self) -> None:
        alphabetical: dict[str, str] = {"type": "alphabeticalByName"}
        names: list[str] = []
        for album in self.ok(rest("getAlbumList2", alphabetical))["albumList2"]["album"]:
            names.append(album["name"])
        self.assertEqual(names, ["Gaia"])
        rock: dict[str, str] = {"type": "byGenre", "genre": "Rock"}
        names = []
        for album in self.ok(rest("getAlbumList2", rock))["albumList2"]["album"]:
            names.append(album["name"])
        self.assertEqual(names, ["Gaia"])
        jazz: dict[str, str] = {"type": "byGenre", "genre": "Jazz"}
        self.assertEqual(self.ok(rest("getAlbumList2", jazz))["albumList2"]["album"], [])

    def test_get_genres_counts_songs_and_albums(self) -> None:
        genres: list[dict] = self.ok(rest("getGenres"))["genres"]["genre"]
        self.assertEqual([(genre["value"], genre["songCount"], genre["albumCount"]) for genre in genres],
                         [("Rock", 1, 1)])

    def test_songs_by_genre_gives_the_songs_of_the_genre(self) -> None:
        songs: list[dict] = self.ok(rest("getSongsByGenre", {"genre": "Rock"}))["songsByGenre"]["song"]
        self.assertEqual([song["id"] for song in songs], [song_id("molinos")])

    def test_random_songs_never_give_the_failed_song(self) -> None:
        songs: list[dict] = self.ok(rest("getRandomSongs", {"size": "500"}))["randomSongs"]["song"]
        titles: list[str] = []
        for song in songs:
            titles.append(song["title"])
        self.assertEqual(sorted(titles), sorted(["Molinos de viento", "Xanandra", "Adagio"]))


class MediaTest(SubsonicTest):

    def test_stream_gives_the_bytes_of_the_file(self) -> None:
        response: httpx.Response = rest("stream", {"id": song_id("molinos")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/mpeg")
        self.assertEqual(response.content, CONTENT)

    def test_stream_with_a_range_gives_those_bytes(self) -> None:
        response: httpx.Response = rest("stream", {"id": song_id("molinos")}, headers={"Range": "bytes=10-19"})
        self.assertEqual(response.status_code, 206, response.text)
        self.assertEqual(response.content, CONTENT[10:20])

    def test_stream_of_an_unknown_song_is_error_70(self) -> None:
        self.assertFailed(rest("stream", {"id": "so-999999"}), 70)

    def test_stream_of_a_failed_song_is_error_70(self) -> None:
        self.assertFailed(rest("stream", {"id": song_id("ghost")}), 70)


class UnsupportedTest(SubsonicTest):

    def test_scrobble_and_starred_answer_ok(self) -> None:
        self.ok(rest("scrobble", {"id": song_id("molinos"), "submission": "true"}))
        self.ok(rest("getStarred2"))

    def test_star_is_not_done_yet_and_says_so(self) -> None:
        response: httpx.Response = rest("star", {"id": song_id("molinos")})
        self.assertFailed(response, 0)
        self.assertIn("Not implemented yet: star", response.json()["subsonic-response"]["error"]["message"])


if __name__ == "__main__":
    unittest.main()
