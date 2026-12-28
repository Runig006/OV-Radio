from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import hashlib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import httpx
from fastapi import FastAPI

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.api_key_service import ApiKeyService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.user_service import UserService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..protocol.subsonic_error import (
    ERROR_API_KEY_AND_USER,
    ERROR_INVALID_API_KEY,
    ERROR_MISSING_PARAMETER,
    ERROR_NOT_FOUND,
    ERROR_WRONG_CREDENTIALS,
)

MODULE_DIR = Path(__file__).resolve().parents[1]

LISTENER = "listener"
OTHER = "other"
OUTSIDER = "outsider"
PASSWORD = "test password"
XML_NAMESPACE = "{http://subsonic.org/restapi}"
# The bytes of every song file streamed here: the ranges are checked against them
CONTENT = bytes(range(256)) * 4


async def create_user(name: str) -> int:
    item = {
        "name": name,
        "password": PASSWORD,
        "permissions": [Permission.LIBRARY_VIEW.value],
    }
    async with session_factory() as session:
        users = await UserService(session).save([item])
    return users[0].id


async def create_placed_song(title: str, artist_id: int, album_id: int | None, genre_id: int | None) -> int:
    song_id = await create_song(title, artist_id, album_id)
    values: dict[str, Any] = {
        "file": f"local://songs/{song_id}.opus",
    }
    if genre_id is not None:
        values["genre_ids"] = [genre_id]
    await save_song_values(song_id, values)
    return song_id


def make_playlist_songs(song_ids: list[int]) -> list[dict[str, int]]:
    entries = []
    for song_id in song_ids:
        entry = {
            "song_id": song_id,
        }
        entries.append(entry)
    return entries


class TestSubsonicEndpoints(ModuleTestCase):
    # The endpoints over HTTP, as a player calls them, with the keys of the core

    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.create_users_and_keys()
        await self.create_catalog()
        app = FastAPI()
        for router in self.module.build_routers():
            app.include_router(router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def create_users_and_keys(self) -> None:
        # The outsider has a key, but only for the MCP
        self.user_ids = {}
        self.keys = {}
        for name in (LISTENER, OTHER, OUTSIDER):
            self.user_ids[name] = await create_user(name)
            modules = [self.module.name]
            if name == OUTSIDER:
                modules = ["mcp"]
            async with session_factory() as session:
                _, key = await ApiKeyService(session).create_key(self.user_ids[name], name, modules)
            self.keys[name] = key

    async def create_catalog(self) -> None:
        async with session_factory() as session:
            genres = await GenreService(session).save([{"name": "Indie"}])
        self.genre_id = genres[0].id
        self.vetusta_id = await create_artist("Vetusta Morla")
        self.mapas_id = await create_album("Mapas", self.vetusta_id, [])
        self.lagunas_id = await create_album("Lagunas", self.vetusta_id, [])
        album_item = {
            "id": self.mapas_id,
            "year": 2014,
        }
        async with session_factory() as session:
            await AlbumService(session).save([album_item])
        self.cuarteles_id = await create_placed_song("Cuarteles de invierno", self.vetusta_id, self.mapas_id,
                                                     self.genre_id)
        self.golpe_id = await create_placed_song("Golpe maestro", self.vetusta_id, self.mapas_id, None)
        self.lagunas_song_id = await create_placed_song("Lagunas", self.vetusta_id, self.lagunas_id, None)

        # An artist whose only song never got its file: no player sees it
        self.ghost_id = await create_artist("Fantasma")
        self.ghost_song_id = await create_song("Nada", self.ghost_id)
        await save_song_values(self.ghost_song_id, {"file_status": FileStatus.FAILED})

    async def call(self, endpoint: str, params: dict[str, Any], user_name: str | None = LISTENER) -> dict[str, Any]:
        query = {
            "f": "json",
            "v": "1.16.1",
            "c": "test",
        }
        if user_name is not None:
            query["apiKey"] = self.keys[user_name]
        query.update(params)
        response = await self.client.get(f"/rest/{endpoint}", params=query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["subsonic-response"]

    def assert_ok(self, answer: dict[str, Any]) -> None:
        self.assertEqual(answer["status"], "ok", answer)

    def assert_error(self, answer: dict[str, Any], code: int) -> None:
        self.assertEqual(answer["status"], "failed", answer)
        self.assertEqual(answer["error"]["code"], code)

    async def call_xml(self, endpoint: str, params: dict[str, Any]) -> ElementTree.Element:
        # The call without f, as the players that read XML make it
        query = {
            "v": "1.16.1",
            "c": "test",
            "apiKey": self.keys[LISTENER],
        }
        query.update(params)
        response = await self.client.get(f"/rest/{endpoint}", params=query)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("application/xml"), response.headers)
        return ElementTree.fromstring(response.content)

    async def create_single(self, title: str, artist_name: str) -> tuple[int, int]:
        # A placed song of a new artist, without album: the ids of the artist and the song
        artist_id = await create_artist(artist_name)
        song_id = await create_placed_song(title, artist_id, None, None)
        return artist_id, song_id

    # region Login

    async def test_the_key_of_the_module_opens(self) -> None:
        self.assert_ok(await self.call("ping", {}))

    async def test_a_key_without_the_module_is_error_44(self) -> None:
        self.assert_error(await self.call("ping", {}, OUTSIDER), ERROR_INVALID_API_KEY)

    async def test_the_token_of_the_key_opens(self) -> None:
        salt = "c0ffee"
        token = hashlib.md5((self.keys[LISTENER] + salt).encode("utf-8")).hexdigest()
        params = {
            "u": LISTENER,
            "t": token,
            "s": salt,
        }
        self.assert_ok(await self.call("ping", params, None))
        params["t"] = "0" * 32
        self.assert_error(await self.call("ping", params, None), ERROR_WRONG_CREDENTIALS)

    async def test_the_key_as_encoded_password_opens(self) -> None:
        params = {
            "u": LISTENER,
            "p": "enc:" + self.keys[LISTENER].encode("utf-8").hex(),
        }
        self.assert_ok(await self.call("ping", params, None))
        params["u"] = OTHER
        self.assert_error(await self.call("ping", params, None), ERROR_WRONG_CREDENTIALS)

    async def test_the_key_as_plain_password_opens(self) -> None:
        params = {
            "u": LISTENER,
            "p": self.keys[LISTENER],
        }
        self.assert_ok(await self.call("ping", params, None))
        params["p"] = "not a key"
        self.assert_error(await self.call("ping", params, None), ERROR_WRONG_CREDENTIALS)

    async def test_api_key_and_user_at_once_is_error_43(self) -> None:
        self.assert_error(await self.call("ping", {"u": LISTENER}), ERROR_API_KEY_AND_USER)

    async def test_nothing_to_log_in_with_is_error_10(self) -> None:
        self.assert_error(await self.call("ping", {}, None), ERROR_MISSING_PARAMETER)

    async def test_without_f_the_answer_is_xml(self) -> None:
        root = await self.call_xml("ping", {})
        self.assertEqual(root.tag, XML_NAMESPACE + "subsonic-response")
        self.assertEqual(root.get("status"), "ok")

    async def test_xml_error_has_status_failed_and_its_code(self) -> None:
        root = await self.call_xml("getSong", {"id": "so-999999"})
        self.assertEqual(root.get("status"), "failed")
        self.assertEqual(root.find(XML_NAMESPACE + "error").get("code"), str(ERROR_NOT_FOUND))

    # endregion

    # region Browsing

    async def test_artists_are_only_the_playable_ones(self) -> None:
        answer = await self.call("getArtists", {})
        names = []
        for index in answer["artists"]["index"]:
            for artist in index["artist"]:
                names.append(artist["name"])
        self.assertEqual(names, ["Vetusta Morla"])

    async def test_an_album_has_its_songs(self) -> None:
        answer = await self.call("getAlbum", {"id": f"al-{self.mapas_id}"})
        titles = []
        for song in answer["album"]["song"]:
            titles.append(song["title"])
        self.assertEqual(sorted(titles), ["Cuarteles de invierno", "Golpe maestro"])
        self.assertEqual(answer["album"]["year"], 2014)

    async def test_a_missing_album_is_error_70(self) -> None:
        self.assert_error(await self.call("getAlbum", {"id": "al-999"}), ERROR_NOT_FOUND)

    async def test_artist_info2_of_a_known_artist_is_empty(self) -> None:
        answer = await self.call("getArtistInfo2", {"id": f"ar-{self.vetusta_id}"})
        self.assert_ok(answer)
        self.assertEqual(answer["artistInfo2"], {})

    async def test_artist_info2_of_a_missing_artist_is_error_70(self) -> None:
        self.assert_error(await self.call("getArtistInfo2", {"id": "ar-999"}), ERROR_NOT_FOUND)

    async def test_album_info2_of_a_known_album_is_an_empty_album_info(self) -> None:
        answer = await self.call("getAlbumInfo2", {"id": f"al-{self.mapas_id}"})
        self.assert_ok(answer)
        self.assertEqual(answer["albumInfo"], {})

    async def test_album_info2_of_a_missing_album_is_error_70(self) -> None:
        self.assert_error(await self.call("getAlbumInfo2", {"id": "al-999"}), ERROR_NOT_FOUND)

    async def test_lyrics_are_error_70_because_none_are_kept(self) -> None:
        params = {
            "artist": "Vetusta Morla",
            "title": "Golpe maestro",
        }
        self.assert_error(await self.call("getLyrics", params), ERROR_NOT_FOUND)

    # endregion

    # region Lists

    async def test_album_list_by_name_goes_by_offset(self) -> None:
        params = {
            "type": "alphabeticalByName",
            "size": 1,
            "offset": 1,
        }
        answer = await self.call("getAlbumList2", params)
        names = []
        for album in answer["albumList2"]["album"]:
            names.append(album["name"])
        self.assertEqual(names, ["Mapas"])

    async def test_album_list_by_year(self) -> None:
        params = {
            "type": "byYear",
            "fromYear": 2010,
            "toYear": 2020,
        }
        answer = await self.call("getAlbumList2", params)
        self.assertEqual(len(answer["albumList2"]["album"]), 1)
        self.assertEqual(answer["albumList2"]["album"][0]["id"], f"al-{self.mapas_id}")

    async def test_album_list_by_genre(self) -> None:
        params = {
            "type": "byGenre",
            "genre": "indie",
        }
        answer = await self.call("getAlbumList2", params)
        self.assertEqual(answer["albumList2"]["album"][0]["id"], f"al-{self.mapas_id}")

    async def test_album_list_of_plays_is_empty(self) -> None:
        answer = await self.call("getAlbumList2", {"type": "frequent"})
        self.assertEqual(answer["albumList2"]["album"], [])

    async def test_top_songs_are_empty_because_no_plays_are_kept(self) -> None:
        answer = await self.call("getTopSongs", {"artist": "Vetusta Morla"})
        self.assert_ok(answer)
        self.assertEqual(answer["topSongs"], {})

    async def test_top_songs_without_artist_is_error_10(self) -> None:
        self.assert_error(await self.call("getTopSongs", {}), ERROR_MISSING_PARAMETER)

    async def test_similar_songs_are_empty_because_no_similarity_is_kept(self) -> None:
        answer = await self.call("getSimilarSongs", {"id": f"so-{self.golpe_id}"})
        self.assert_ok(answer)
        self.assertEqual(answer["similarSongs"], {})

    async def test_similar_songs_without_id_is_error_10(self) -> None:
        self.assert_error(await self.call("getSimilarSongs", {}), ERROR_MISSING_PARAMETER)

    async def test_random_songs_are_playable_and_as_many_as_asked(self) -> None:
        answer = await self.call("getRandomSongs", {"size": 2})
        self.assertEqual(len(answer["randomSongs"]["song"]), 2)
        for song in answer["randomSongs"]["song"]:
            self.assertEqual(song["artist"], "Vetusta Morla")

    async def test_search3_finds_each_kind(self) -> None:
        answer = await self.call("search3", {"query": "lagunas"})
        result = answer["searchResult3"]
        self.assertEqual(len(result["album"]), 1)
        self.assertEqual(result["song"][0]["title"], "Lagunas")
        self.assertEqual(result["artist"], [])
        answer = await self.call("search3", {"query": "vetusta"})
        self.assertEqual(answer["searchResult3"]["artist"][0]["name"], "Vetusta Morla")

    async def test_search3_with_an_empty_query_gives_everything(self) -> None:
        params = {
            "query": '""',
            "songCount": 500,
        }
        answer = await self.call("search3", params)
        self.assertEqual(len(answer["searchResult3"]["song"]), 3)

    async def test_genres_and_their_songs(self) -> None:
        genres = await self.call("getGenres", {})
        self.assertEqual(genres["genres"]["genre"][0]["value"], "Indie")
        songs = await self.call("getSongsByGenre", {"genre": "Indie"})
        titles = []
        for song in songs["songsByGenre"]["song"]:
            titles.append(song["title"])
        self.assertEqual(titles, ["Cuarteles de invierno"])

    # endregion

    # region Songs and artists

    async def test_an_artist_has_its_playable_albums(self) -> None:
        answer = await self.call("getArtist", {"id": f"ar-{self.vetusta_id}"})
        self.assertEqual(answer["artist"]["name"], "Vetusta Morla")
        self.assertEqual(answer["artist"]["albumCount"], 2)
        album_ids = []
        for album in answer["artist"]["album"]:
            album_ids.append(album["id"])
        self.assertEqual(album_ids, [f"al-{self.lagunas_id}", f"al-{self.mapas_id}"])

    async def test_an_artist_with_only_a_single_has_no_album(self) -> None:
        artist_id, _ = await self.create_single("Adagio for Strings", "Tiësto")
        answer = await self.call("getArtist", {"id": f"ar-{artist_id}"})
        self.assertEqual(answer["artist"]["albumCount"], 0)
        self.assertEqual(answer["artist"]["album"], [])

    async def test_a_song_of_an_album_has_its_album_and_genre(self) -> None:
        answer = await self.call("getSong", {"id": f"so-{self.cuarteles_id}"})
        self.assertEqual(answer["song"]["albumId"], f"al-{self.mapas_id}")
        self.assertEqual(answer["song"]["album"], "Mapas")
        self.assertEqual(answer["song"]["genre"], "Indie")

    async def test_a_single_has_no_album(self) -> None:
        _, song_id = await self.create_single("Adagio for Strings", "Tiësto")
        answer = await self.call("getSong", {"id": f"so-{song_id}"})
        self.assertNotIn("albumId", answer["song"])
        self.assertNotIn("album", answer["song"])

    async def test_a_song_without_its_file_is_error_70(self) -> None:
        answer = await self.call("getSong", {"id": f"so-{self.ghost_song_id}"})
        self.assert_error(answer, ERROR_NOT_FOUND)

    # endregion

    # region Search

    async def test_search3_finds_names_typed_without_their_accents(self) -> None:
        await self.create_single("Molinos de viento", "Mägo de Oz")
        answer = await self.call("search3", {"query": "mago de oz"})
        names = []
        for artist in answer["searchResult3"]["artist"]:
            names.append(artist["name"])
        self.assertEqual(names, ["Mägo de Oz"])

    async def test_search2_finds_the_songs_of_the_text(self) -> None:
        answer = await self.call("search2", {"query": "golpe"})
        song_ids = []
        for song in answer["searchResult2"]["song"]:
            song_ids.append(song["id"])
        self.assertEqual(song_ids, [f"so-{self.golpe_id}"])

    # endregion

    # region Stream

    async def place_file(self, song_id: int) -> None:
        # The bytes of the song where the local storage of the tests keeps it, and the size placing would set
        path = TEMP_DIR / "storage" / "songs" / f"{song_id}.opus"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(CONTENT)
        await save_song_values(song_id, {"size": len(CONTENT)})

    async def stream(self, song_id: str, headers: dict[str, str]) -> httpx.Response:
        query = {
            "v": "1.16.1",
            "c": "test",
            "apiKey": self.keys[LISTENER],
            "id": song_id,
        }
        return await self.client.get("/rest/stream", params=query, headers=headers)

    async def test_stream_gives_the_bytes_of_the_file(self) -> None:
        await self.place_file(self.golpe_id)
        response = await self.stream(f"so-{self.golpe_id}", {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.content, CONTENT)

    async def test_stream_with_a_range_gives_those_bytes(self) -> None:
        await self.place_file(self.golpe_id)
        response = await self.stream(f"so-{self.golpe_id}", {"Range": "bytes=10-19"})
        self.assertEqual(response.status_code, 206, response.text)
        self.assertEqual(response.headers["content-range"], f"bytes 10-19/{len(CONTENT)}")
        self.assertEqual(response.content, CONTENT[10:20])

    async def test_stream_of_an_unknown_or_failed_song_is_error_70(self) -> None:
        for song_id in ("so-999999", f"so-{self.ghost_song_id}"):
            response = await self.stream(song_id, {})
            self.assertEqual(response.status_code, 200, response.text)
            root = ElementTree.fromstring(response.content)
            self.assertEqual(root.find(XML_NAMESPACE + "error").get("code"), str(ERROR_NOT_FOUND))

    # endregion

    # region Playlists

    async def create_playlists(self) -> dict[str, int]:
        # Mine is private with its songs out of id order; the other user has a public one and a private one
        items = [
            {
                "name": "Mine",
                "users": [{"user_id": self.user_ids[LISTENER], "can_edit": True}],
                "public": False,
                "songs": make_playlist_songs([self.golpe_id, self.cuarteles_id]),
            },
            {
                "name": "Shared",
                "users": [{"user_id": self.user_ids[OTHER], "can_edit": True}],
                "public": True,
                "songs": make_playlist_songs([self.lagunas_song_id]),
            },
            {
                "name": "Hidden",
                "users": [{"user_id": self.user_ids[OTHER], "can_edit": True}],
                "public": False,
                "songs": make_playlist_songs([self.cuarteles_id]),
            },
        ]
        async with session_factory() as session:
            playlists = await PlaylistService(session).save(items)
        ids = {}
        for playlist in playlists:
            ids[playlist.name] = playlist.id
        return ids

    async def test_playlists_are_the_own_and_the_public_ones(self) -> None:
        await self.create_playlists()
        answer = await self.call("getPlaylists", {})
        by_name = {}
        for playlist in answer["playlists"]["playlist"]:
            by_name[playlist["name"]] = playlist
        self.assertEqual(list(by_name), ["Mine", "Shared"])
        self.assertEqual(by_name["Mine"]["owner"], LISTENER)
        self.assertFalse(by_name["Mine"]["public"])
        self.assertEqual(by_name["Mine"]["songCount"], 2)
        self.assertEqual(by_name["Shared"]["owner"], OTHER)
        self.assertTrue(by_name["Shared"]["public"])

    async def test_a_playlist_gives_its_songs_in_playlist_order(self) -> None:
        ids = await self.create_playlists()
        answer = await self.call("getPlaylist", {"id": f"pl-{ids['Mine']}"})
        song_ids = []
        for entry in answer["playlist"]["entry"]:
            song_ids.append(entry["id"])
        self.assertEqual(song_ids, [f"so-{self.golpe_id}", f"so-{self.cuarteles_id}"])
        self.assertEqual(answer["playlist"]["songCount"], 2)

    async def test_a_public_playlist_of_another_user_can_be_read(self) -> None:
        ids = await self.create_playlists()
        answer = await self.call("getPlaylist", {"id": f"pl-{ids['Shared']}"})
        self.assertEqual(answer["playlist"]["entry"][0]["id"], f"so-{self.lagunas_song_id}")

    async def test_a_private_playlist_of_another_user_is_error_70(self) -> None:
        ids = await self.create_playlists()
        answer = await self.call("getPlaylist", {"id": f"pl-{ids['Hidden']}"})
        self.assert_error(answer, ERROR_NOT_FOUND)

    async def give_playlist_cover(self, playlist_id: int) -> bytes:
        # A cover file in the local storage, saved straight into the playlist
        content = f"cover of playlist {playlist_id}".encode("utf-8")
        key = f"_Playlists/List ({playlist_id})/images/cover.webp"
        path = TEMP_DIR / "storage" / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        async with session_factory() as session:
            await PlaylistService(session).save([{"id": playlist_id, "cover": "local://" + key}])
        return content

    async def test_a_playlist_with_a_cover_says_so_and_gives_it(self) -> None:
        ids = await self.create_playlists()
        content = await self.give_playlist_cover(ids["Mine"])

        answer = await self.call("getPlaylists", {})
        cover_by_name = {}
        for playlist in answer["playlists"]["playlist"]:
            cover_by_name[playlist["name"]] = playlist.get("coverArt")
        self.assertEqual(cover_by_name, {"Mine": f"pl-{ids['Mine']}", "Shared": None})
        query = {"f": "json", "v": "1.16.1", "c": "test", "apiKey": self.keys[LISTENER], "id": f"pl-{ids['Mine']}"}
        response = await self.client.get("/rest/getCoverArt", params=query)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, content)

    async def test_the_cover_of_a_private_playlist_of_another_user_is_error_70(self) -> None:
        ids = await self.create_playlists()
        await self.give_playlist_cover(ids["Hidden"])
        self.assert_error(await self.call("getCoverArt", {"id": f"pl-{ids['Hidden']}"}), ERROR_NOT_FOUND)
        self.assert_error(await self.call("getCoverArt", {"id": f"pl-{ids['Shared']}"}), ERROR_NOT_FOUND)

    # endregion

    async def test_an_endpoint_still_missing_says_so(self) -> None:
        answer = await self.call("getStarred2", {})
        self.assertEqual(answer["status"], "failed")
        self.assertIn("Not implemented yet: getStarred2", answer["error"]["message"])
