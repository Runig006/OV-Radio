import ov_radio.testing.test_environment  # noqa: F401

from typing import Any
from unittest.mock import patch

from ov_radio.database.sessions import session_factory
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, make_external_id
from ov_radio.testing.http_test_case import HttpTestCase

LISTER_NAME = "fakeghostlister"
FAILING_NAME = "fakeghostfailing"
GHOST_KEY = "fakeghost.test"
GHOST_KEYS = {
    "key_types": {
        "group": {
            "entities": ["albums"],
            "fields": ["id"],
            "url": "https://ghost.test/group/{id}",
        },
        "recording": {
            "entities": ["songs"],
            "fields": ["id"],
            "url": "https://ghost.test/recording/{id}",
        },
    },
}


def build_album_hint(title: str, group_id: str | None, year: int | None = None) -> AlbumHint:
    external_ids = []
    if group_id is not None:
        external_ids.append(AlbumExternalId(provider=GHOST_KEY, key_type="group", external_id=group_id, source=LISTER_NAME))
    return AlbumHint(title=title, artists=["Ada"], year=year, external_ids=external_ids)


def build_song_hint(title: str, recording_id: str | None, duration: int | None = 200,
                    artists: list[str] | None = None) -> SongHint:
    external_ids = []
    if recording_id is not None:
        external_id = SongExternalId(provider=GHOST_KEY, key_type="recording", external_id=recording_id,
                                     source=LISTER_NAME)
        external_ids.append(external_id)
    return SongHint(
        title=title,
        artists=artists if artists is not None else ["Ada"],
        album="Album",
        duration=duration,
        external_ids=external_ids,
    )


class FakeListerModule(Module):
    # Knows the albums and the songs it was given, whatever it is asked for, and keeps what it was asked
    def __init__(self, albums: list[AlbumHint], songs: list[SongHint]) -> None:
        self.albums = albums
        self.songs = songs
        self.artist_ids: list[int] = []
        self.asked_albums: list[AlbumHint] = []

    async def list_artist_albums(self, artist_id: int, context: ModuleContext) -> list[AlbumHint]:
        self.artist_ids.append(artist_id)
        return list(self.albums)

    async def list_album_songs(self, album: AlbumHint, context: ModuleContext) -> list[SongHint]:
        self.asked_albums.append(album)
        return list(self.songs)


class FailingListerModule(Module):
    async def list_artist_albums(self, artist_id: int, context: ModuleContext) -> list[AlbumHint]:
        raise RuntimeError("The service is down")

    async def list_album_songs(self, album: AlbumHint, context: ModuleContext) -> list[SongHint]:
        raise RuntimeError("The service is down")


class TestGhostRoutes(HttpTestCase):
    # /artists/ghosts lists the albums of an artist the library does not have and /albums/ghosts the songs of an album,
    # as the modules that know discographies know them

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {GHOST_KEY: ExternalKey(GHOST_KEY, GHOST_KEYS)}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.artist_id = await create_artist("Ada")
        self.other_artist_id = await create_artist("Bo")
        await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])

    # region Helpers

    async def start_modules(self, listers: dict[str, Module]) -> None:
        priority = 10
        for name, lister in listers.items():
            loaded = self.add_module(name, lister, priority=priority)
            await get_module_registry().start_module(loaded)
            priority = priority + 10
        await self.register_settings()

    async def list_ghost_albums(self, artist_id: int) -> Any:
        return await self.client.request("QUERY", "/artists/ghosts", json={"id": artist_id})

    async def list_ghost_songs(self, body: dict[str, Any]) -> Any:
        return await self.client.request("QUERY", "/albums/ghosts", json=body)

    def list_titles(self, response: Any, key: str) -> list[str]:
        titles = []
        for item in response.json()["results"][0][key]:
            titles.append(item["title"])
        return titles

    # endregion

    # region Albums

    async def test_the_ghost_albums_are_the_ones_of_the_artist_the_library_does_not_have(self) -> None:
        # One is had by its external id under another name, one by its name; the album of another artist is no proof
        await create_album("Had By Id", self.artist_id, [make_external_id(GHOST_KEY, "group", "g1")])
        await create_album("Had, by name!", self.artist_id, [])
        await create_album("Ghost", self.other_artist_id, [])
        albums = [
            build_album_hint("Renamed", "g1"),
            build_album_hint("had by NAME", "g2"),
            build_album_hint("Ghost", "g3", 2001),
        ]
        lister = FakeListerModule(albums, [])
        await self.start_modules({LISTER_NAME: lister})

        response = await self.list_ghost_albums(self.artist_id)

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), {
            "results": [{
                "module": LISTER_NAME,
                "albums": [build_album_hint("Ghost", "g3", 2001).to_payload()],
            }],
        })
        self.assertEqual(lister.artist_ids, [self.artist_id])

    async def test_a_lister_that_fails_answers_its_error_and_the_others_still_answer(self) -> None:
        await self.start_modules({
            FAILING_NAME: FailingListerModule(),
            LISTER_NAME: FakeListerModule([build_album_hint("Ghost", "g3")], [build_song_hint("Missing", "r9")]),
        })
        album_id = await create_album("Album", self.artist_id, [])

        albums = await self.list_ghost_albums(self.artist_id)
        songs = await self.list_ghost_songs({"id": album_id})

        for response in (albums, songs):
            self.assertEqual(response.status_code, 200, msg=response.text)
            self.assertEqual(response.json()["results"][0], {"module": FAILING_NAME, "error": "The service is down"})
            self.assertEqual(response.json()["results"][1]["module"], LISTER_NAME)
        self.assertEqual(len(albums.json()["results"][1]["albums"]), 1)
        self.assertEqual(len(songs.json()["results"][1]["songs"]), 1)

    async def test_without_a_running_lister_the_ghosts_are_refused(self) -> None:
        album_id = await create_album("Album", self.artist_id, [])

        albums = await self.list_ghost_albums(self.artist_id)
        songs = await self.list_ghost_songs({"id": album_id})

        for response in (albums, songs):
            self.assertEqual(response.status_code, 422, msg=response.text)
            self.assertEqual(response.json(), {"detail": "No running module knows discographies"})

    async def test_the_ghosts_of_an_artist_or_an_album_that_does_not_exist_are_not_found(self) -> None:
        await self.start_modules({LISTER_NAME: FakeListerModule([], [])})

        albums = await self.list_ghost_albums(9999)
        songs = await self.list_ghost_songs({"id": 9999})

        self.assertEqual(albums.status_code, 404, msg=albums.text)
        self.assertEqual(songs.status_code, 404, msg=songs.text)

    # endregion

    # region Songs

    async def test_the_ghost_songs_of_an_album_of_the_library_leave_out_the_ones_the_library_has(self) -> None:
        # Its own song by its title whatever its length, one by an external id, one by the proofs of the search; a song
        # in the trash is not had
        album_id = await create_album("Album", self.artist_id, [make_external_id(GHOST_KEY, "group", "g1")])
        await create_song("Same Title", self.artist_id, album_id)
        await create_song("Elsewhere", self.artist_id, None, None, [make_external_id(GHOST_KEY, "recording", "r1")])
        await create_song("Proven", self.artist_id)
        trashed_id = await create_song("Trashed", self.artist_id, None, None,
                                       [make_external_id(GHOST_KEY, "recording", "r2")])
        async with session_factory() as session:
            await SongService(session).delete([trashed_id], trash=True)
        songs = [
            build_song_hint("same title", None, 300),
            build_song_hint("Renamed", "r1", 999),
            build_song_hint("Proven", None, 203),
            build_song_hint("Trashed", "r2", 999),
            build_song_hint("Missing", "r9"),
        ]
        lister = FakeListerModule([], songs)
        await self.start_modules({LISTER_NAME: lister})

        response = await self.list_ghost_songs({"id": album_id})

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(self.list_titles(response, "songs"), ["Trashed", "Missing"])
        self.assertEqual(response.json()["results"][0]["songs"][1], build_song_hint("Missing", "r9").to_payload())
        asked = lister.asked_albums[0]
        self.assertEqual(asked.title, "Album")
        self.assertEqual(asked.artists, ["Ada"])
        self.assertEqual(asked.find_external_id(GHOST_KEY, "group"), "g1")

    async def test_a_ghost_album_saved_as_it_came_is_an_album_of_the_library(self) -> None:
        # The front saves the ghost the user opens, empty, of the artist of the page and with the external ids of its
        # module: it is no ghost any more, and its songs are asked by those ids
        lister = FakeListerModule([build_album_hint("Ghost", "g3", 2001)], [build_song_hint("Missing", "r9")])
        await self.start_modules({LISTER_NAME: lister})
        listed = await self.list_ghost_albums(self.artist_id)
        ghost = listed.json()["results"][0]["albums"][0]
        item = {
            "name": ghost["title"],
            "year": ghost["year"],
            "artist_ids": [self.artist_id],
            "external_ids": ghost["external_ids"],
        }

        saved = await self.client.post("/albums/save", json=[item])

        self.assertEqual(saved.status_code, 200, msg=saved.text)
        albums = await self.list_ghost_albums(self.artist_id)
        songs = await self.list_ghost_songs({"id": saved.json()[0]["id"]})
        self.assertEqual(albums.json()["results"][0]["albums"], [])
        self.assertEqual(self.list_titles(songs, "songs"), ["Missing"])
        self.assertEqual(lister.asked_albums[0].find_external_id(GHOST_KEY, "group"), "g3")

    async def test_the_ghost_songs_need_the_id_of_an_album_of_the_library(self) -> None:
        # A ghost album is saved before its songs are asked: one as it came is not taken
        await self.start_modules({LISTER_NAME: FakeListerModule([], [])})
        wrongs = [
            {},
            {"album": build_album_hint("Ghost", "g3").to_payload()},
        ]
        for wrong in wrongs:
            response = await self.list_ghost_songs(wrong)

            self.assertEqual(response.status_code, 422, msg=f"{wrong}: {response.text}")

    async def test_the_ghosts_need_the_edit_permission(self) -> None:
        await self.start_modules({LISTER_NAME: FakeListerModule([], [])})
        album_id = await create_album("Album", self.artist_id, [])
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])

        albums = await self.list_ghost_albums(self.artist_id)
        songs = await self.list_ghost_songs({"id": album_id})

        self.assertEqual(albums.status_code, 403, msg=albums.text)
        self.assertEqual(songs.status_code, 403, msg=songs.text)

    # endregion
