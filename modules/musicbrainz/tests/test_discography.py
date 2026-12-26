import ov_radio.testing.test_environment  # noqa: F401

from pathlib import Path
from typing import Any
from unittest import mock

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.testing.catalog_samples import create_artist, make_external_id
from ov_radio.testing.module_test_case import ModuleTestCase

from ..clients.request_pacer import RequestPacer
from ..matching.recording_info import VARIOUS_ARTISTS_ID
from ..musicbrainz_module import MusicbrainzModule

MODULE_DIR = Path(__file__).resolve().parents[1]
SETTINGS = {
    "contact": "test@example.com",
    "merge_songs": True,
}
PROVIDER = "musicbrainz.org"
ARTIST_ID = "aaaaaaaa-0000-0000-0000-000000000001"
NAMESAKE_ID = "aaaaaaaa-0000-0000-0000-000000000002"
GROUP_ID = "bbbbbbbb-0000-0000-0000-000000000001"


async def skip_turn(self: RequestPacer) -> None:
    return None


def make_credit(artist_id: str, name: str) -> list[dict[str, Any]]:
    return [{"name": name, "joinphrase": "", "artist": {"id": artist_id, "name": name}}]


def make_group(group_id: str, title: str, date: str, primary_type: str = "Album",
               secondary_types: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": group_id,
        "title": title,
        "primary-type": primary_type,
        "secondary-types": secondary_types or [],
        "first-release-date": date,
        "artist-credit": make_credit(ARTIST_ID, "Ada"),
    }


def make_track(recording_id: str, title: str, length: int | None,
               credit: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    track = {
        "id": "track-" + recording_id,
        "title": title,
        "length": length,
        "recording": {
            "id": recording_id,
            "title": title,
            "length": length,
        },
    }
    if credit is not None:
        track["artist-credit"] = credit
    return track


def make_release(release_id: str, date: str, media: list[list[dict[str, Any]]]) -> dict[str, Any]:
    built_media = []
    for position, tracks in enumerate(media):
        built_media.append({"position": position + 1, "tracks": tracks})
    return {
        "id": release_id,
        "date": date,
        "status": "Official",
        "media": built_media,
    }


class TestDiscography(ModuleTestCase):
    # The web service of MusicBrainz is a fake: the browses answer the albums and the releases given, by pages of two
    # albums; the searches answer the artists and the albums given
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.groups: list[dict[str, Any]] = []
        self.releases: list[dict[str, Any]] = []
        self.found_artists: list[dict[str, Any]] = []
        self.found_groups: list[dict[str, Any]] = []

        def build_http_client(owner: object, contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        patchers = [
            mock.patch.object(RequestPacer, "wait_turn", skip_turn),
            mock.patch.object(MusicbrainzModule, "build_http_client", build_http_client),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = request.url.params
        if request.url.path == "/ws/2/artist":
            return httpx.Response(200, json={"artists": self.found_artists})
        if request.url.path == "/ws/2/release-group" and "query" in params:
            return httpx.Response(200, json={"release-groups": self.found_groups})
        if request.url.path == "/ws/2/release-group":
            offset = int(params["offset"])
            page = self.groups[offset:offset + 2]
            return httpx.Response(200, json={"release-group-count": len(self.groups), "release-groups": page})
        if request.url.path == "/ws/2/release":
            return httpx.Response(200, json={"releases": self.releases})
        return httpx.Response(404)

    def build_context(self, session: Any, settings: dict[str, Any] | None = None) -> ModuleContext:
        return ModuleContext(session, settings if settings is not None else SETTINGS, {}, None)

    async def list_albums(self, artist_id: int) -> list[AlbumHint]:
        async with session_factory() as session:
            return await self.module.list_artist_albums(artist_id, self.build_context(session))

    async def list_songs(self, album: AlbumHint) -> list[Any]:
        async with session_factory() as session:
            return await self.module.list_album_songs(album, self.build_context(session))

    async def create_known_artist(self) -> int:
        artist_id = await create_artist("Ada")
        async with session_factory() as session:
            await ArtistService(session).save([{
                "id": artist_id,
                "external_ids": [make_external_id(PROVIDER, "artist", ARTIST_ID)],
            }])
        return artist_id

    def list_browsed(self, path: str) -> list[httpx.Request]:
        requests = []
        for request in self.requests:
            if request.url.path == path and "query" not in request.url.params:
                requests.append(request)
        return requests

    # region Albums

    async def test_the_albums_of_an_artist_are_its_own_albums_and_eps_the_newest_first(self) -> None:
        # Every page is read; a live, a compilation and a single are left out, and the ones without date go last
        self.groups = [
            make_group("g-old", "Old", "2001-05-01"),
            make_group("g-live", "Live", "2003", secondary_types=["Live"]),
            make_group("g-undated", "Undated", ""),
            make_group("g-ep", "Short", "2010-02", primary_type="EP"),
            make_group("g-single", "One", "2011", primary_type="Single"),
            make_group("g-new", "New", "2020-01-01"),
        ]
        self.groups[5]["artist-credit"] = make_credit(ARTIST_ID, "Ada") + make_credit(VARIOUS_ARTISTS_ID, "Various")
        artist_id = await self.create_known_artist()

        albums = await self.list_albums(artist_id)

        titles = []
        for album in albums:
            titles.append(album.title)
        self.assertEqual(titles, ["New", "Short", "Old", "Undated"])
        self.assertEqual(albums[0].year, 2020)
        self.assertEqual(albums[0].artists, ["Ada"])
        self.assertIsNone(albums[3].year)
        self.assertEqual(albums[0].find_external_id(PROVIDER, "release-group"), "g-new")
        self.assertEqual(albums[0].external_ids[0].source, self.module.name)
        browsed = self.list_browsed("/ws/2/release-group")
        self.assertEqual(len(browsed), 3)
        self.assertEqual(browsed[0].url.params["artist"], ARTIST_ID)
        self.assertEqual(browsed[0].url.params["type"], "album|ep")

    async def test_an_artist_without_its_id_is_the_only_one_of_its_name(self) -> None:
        self.found_artists = [
            {"id": ARTIST_ID, "name": "ADA!"},
            {"id": NAMESAKE_ID, "name": "Ada Lovelace"},
        ]
        self.groups = [make_group("g-new", "New", "2020")]
        artist_id = await create_artist("Ada")

        albums = await self.list_albums(artist_id)

        self.assertEqual(len(albums), 1)
        self.assertEqual(self.list_browsed("/ws/2/release-group")[0].url.params["artist"], ARTIST_ID)

    async def test_an_artist_whose_name_two_artists_have_has_no_albums(self) -> None:
        self.found_artists = [
            {"id": ARTIST_ID, "name": "Ada"},
            {"id": NAMESAKE_ID, "name": "Ada"},
        ]
        self.groups = [make_group("g-new", "New", "2020")]
        artist_id = await create_artist("Ada")

        albums = await self.list_albums(artist_id)

        self.assertEqual(albums, [])
        self.assertEqual(self.list_browsed("/ws/2/release-group"), [])

    async def test_without_a_contact_nothing_is_asked(self) -> None:
        artist_id = await self.create_known_artist()
        album = AlbumHint(title="New", artists=["Ada"])

        async with session_factory() as session:
            with self.assertRaises(InvalidInputError):
                await self.module.list_artist_albums(artist_id, self.build_context(session, {"contact": " "}))
            with self.assertRaises(InvalidInputError):
                await self.module.list_album_songs(album, self.build_context(session, {"contact": None}))

        self.assertEqual(self.requests, [])

    # endregion

    # region Songs

    async def test_the_songs_of_an_album_are_the_tracks_of_its_first_release_disc_after_disc(self) -> None:
        # The deluxe one came later; a recording twice in it is listed once, and a track without its own credit is of the
        # artists of its album
        guest = make_credit(ARTIST_ID, "Ada") + make_credit(NAMESAKE_ID, "Bo")
        self.releases = [
            make_release("deluxe", "2011-01-01", [[make_track("r1", "Intro", 61499), make_track("r9", "Bonus", 100000)]]),
            make_release("first", "2010-03-04", [
                [make_track("r1", "Intro", 61499), make_track("r2", "Duet", None, guest)],
                [make_track("r1", "Intro", 61499), make_track("r3", "Outro", 200600)],
            ]),
            make_release("undated", "", [[make_track("r1", "Intro", 61499)]]),
        ]
        group_id = AlbumExternalId(provider=PROVIDER, key_type="release-group", external_id=GROUP_ID, source="test")
        album = AlbumHint(title="The Album", artists=["Ada"], year=2010, external_ids=[group_id])

        songs = await self.list_songs(album)

        rows = []
        for song in songs:
            rows.append((song.title, song.artists, song.duration, song.external_ids[0].external_id))
        self.assertEqual(rows, [
            ("Intro", ["Ada"], 61, "r1"),
            ("Duet", ["Ada", "Bo"], None, "r2"),
            ("Outro", ["Ada"], 201, "r3"),
        ])
        self.assertEqual(songs[0].album, "The Album")
        self.assertEqual(songs[0].release_date, "2010-03-04")
        self.assertEqual(songs[0].external_ids[0].provider, PROVIDER)
        self.assertEqual(songs[0].external_ids[0].key_type, "recording")
        browsed = self.list_browsed("/ws/2/release")
        self.assertEqual(browsed[0].url.params["release-group"], GROUP_ID)
        self.assertEqual(browsed[0].url.params["status"], "official")

    async def test_an_album_without_its_id_is_the_first_album_of_its_name(self) -> None:
        self.found_groups = [
            make_group("g-single", "The Album", "2010", primary_type="Single"),
            make_group("g-other", "Another", "2010"),
            make_group(GROUP_ID, "the album", "2010"),
        ]
        self.releases = [make_release("first", "2010", [[make_track("r1", "Intro", 61000)]])]

        songs = await self.list_songs(AlbumHint(title="The Album", artists=["Ada"]))

        self.assertEqual(len(songs), 1)
        self.assertEqual(self.list_browsed("/ws/2/release")[0].url.params["release-group"], GROUP_ID)

    async def test_an_album_musicbrainz_does_not_know_has_no_songs(self) -> None:
        self.found_groups = [make_group("g-other", "Another", "2010")]

        songs = await self.list_songs(AlbumHint(title="The Album", artists=["Ada"]))

        self.assertEqual(songs, [])
        self.assertEqual(self.list_browsed("/ws/2/release"), [])

    # endregion
