from ov_radio.testing.test_environment import TEMP_DIR

import unittest
from collections.abc import AsyncIterator
from pathlib import Path
from unittest import mock

from ov_radio.config import get_settings
from ov_radio.database.sessions import session_factory
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import Song
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_picture
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song
from ov_radio.testing.http_test_case import HttpTestCase

# The local storage of the test environment
STORAGE_DIR = TEMP_DIR / "storage"
PICTURE_BYTES = b"RIFF fake webp"
COVER_KEY = "Artist (1)/Album (1)/cover/0123456789abcdef.webp"

# The work folder of the test environment, where an upload is received, and the staging inside it
WORK_DIR = TEMP_DIR / "work"
STAGING_DIR = WORK_DIR / "temp"


class TestImages(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        self.artist_id = await create_artist("Artist")
        self.album_id = await create_album("Album", self.artist_id, [])

    async def save_cover(self, key: str, content: bytes | None) -> None:
        if content is not None:
            path = STORAGE_DIR / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        async with session_factory() as session:
            await AlbumService(session).save([{"id": self.album_id, "cover": "local://" + key}])

    async def test_a_cover_is_served_with_a_cache_that_never_ends(self) -> None:
        await self.save_cover(COVER_KEY, PICTURE_BYTES)
        response = await self.client.get(f"/images/albums/{self.album_id}/0123456789abcdef.webp")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, PICTURE_BYTES)
        self.assertEqual(response.headers["content-type"], "image/webp")
        self.assertEqual(response.headers["cache-control"], "private, max-age=31536000, immutable")

    async def test_an_artist_picture_is_served_by_its_own_kind(self) -> None:
        key = "Artist (1)/image/fedcba9876543210.webp"
        path = STORAGE_DIR / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PICTURE_BYTES)
        async with session_factory() as session:
            await ArtistService(session).save([{"id": self.artist_id, "image": "local://" + key}])
        response = await self.client.get(f"/images/artists/{self.artist_id}/fedcba9876543210.webp")
        self.assertEqual(response.status_code, 200)
        missing = await self.client.get(f"/images/albums/{self.artist_id}/fedcba9876543210.webp")
        self.assertEqual(missing.status_code, 404)

    async def test_what_is_not_the_picture_of_the_row_is_404(self) -> None:
        self.assertEqual((await self.client.get(f"/images/albums/{self.album_id}/x.webp")).status_code, 404)
        await self.save_cover(COVER_KEY, PICTURE_BYTES)
        self.assertEqual((await self.client.get(f"/images/albums/{self.album_id}/other.webp")).status_code, 404)
        self.assertEqual((await self.client.get("/images/albums/999/0123456789abcdef.webp")).status_code, 404)
        self.assertEqual((await self.client.get(f"/images/genres/{self.album_id}/x.webp")).status_code, 422)

    async def test_a_picture_whose_file_is_gone_is_404(self) -> None:
        await self.save_cover("Artist (1)/Album (1)/cover/gone.webp", None)
        self.assertEqual((await self.client.get(f"/images/albums/{self.album_id}/gone.webp")).status_code, 404)



@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestPictureUploads(HttpTestCase):
    # What a person puts or takes out: the picture is kept as WebP in staging, in the place of the one the row had

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.editor_id = await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])
        self.artist_id = await create_artist("Artist")
        self.album_id = await create_album("Album", self.artist_id, [])
        self.song_id = await create_song("Song", self.artist_id, self.album_id)
        folder = TEMP_DIR / "pictures"
        folder.mkdir(parents=True, exist_ok=True)
        self.picture = make_picture(folder / "picture.png", "32x24").read_bytes()

    # region Helpers

    async def put(self, kind: str, row_id: int, content: bytes) -> int:
        response = await self.client.put(f"/images/{kind}/{row_id}", content=content)
        return response.status_code

    async def read_ref(self, model: type, row_id: int, column: str) -> str | None:
        async with session_factory() as session:
            row = await session.get(model, row_id)
            return getattr(row, column)

    async def make_playlist(self, users: list[dict]) -> int:
        async with session_factory() as session:
            playlists = await PlaylistService(session).save([{"name": "Rock", "users": users}])
        return playlists[0].id

    def list_work_files(self) -> set[Path]:
        # The files in the work folder and in staging: what an upload leaves behind is there
        found = set()
        for folder in (WORK_DIR, STAGING_DIR):
            if folder.exists():
                for path in folder.iterdir():
                    if path.is_file():
                        found.add(path)
        return found

    # endregion

    async def test_the_picture_of_a_person_takes_the_place_of_the_one_there_was(self) -> None:
        async with session_factory() as session:
            await AlbumService(session).save([{"id": self.album_id, "cover": "local://" + COVER_KEY}])

        self.assertEqual(await self.put("albums", self.album_id, self.picture), 204)

        ref = await self.read_ref(Album, self.album_id, "cover")
        self.assertTrue(ref.startswith("temp://"), ref)
        self.assertTrue(ref.endswith(".webp"), ref)
        name = ref.split("/")[-1]
        response = await self.client.get(f"/images/albums/{self.album_id}/{name}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content[0:4], b"RIFF")
        self.assertEqual(response.content[8:12], b"WEBP")

    async def test_every_kind_takes_its_picture_in_its_own_column(self) -> None:
        playlist_id = await self.make_playlist([{"user_id": self.editor_id, "can_edit": True}])
        rows = {
            "artists": (Artist, self.artist_id, "image"),
            "songs": (Song, self.song_id, "cover"),
            "playlists": (Playlist, playlist_id, "cover"),
        }
        for kind, (model, row_id, column) in rows.items():
            self.assertEqual(await self.put(kind, row_id, self.picture), 204, msg=kind)
            ref = await self.read_ref(model, row_id, column)
            self.assertTrue(ref.startswith("temp://"), msg=kind)
            name = ref.split("/")[-1]
            self.assertEqual((await self.client.get(f"/images/{kind}/{row_id}/{name}")).status_code, 200, msg=kind)
        self.assertIsNone(await self.read_ref(Album, self.album_id, "cover"))

    async def test_what_is_not_a_picture_is_422_and_leaves_nothing(self) -> None:
        files = self.list_work_files()
        self.assertEqual(await self.put("albums", self.album_id, b"no picture at all"), 422)
        self.assertEqual(await self.put("albums", self.album_id, b""), 422)
        self.assertIsNone(await self.read_ref(Album, self.album_id, "cover"))
        self.assertEqual(self.list_work_files(), files)

    async def test_a_picture_bigger_than_the_limit_is_413_whether_it_says_its_size_or_not(self) -> None:
        async def stream_picture() -> AsyncIterator[bytes]:
            yield self.picture

        files = self.list_work_files()
        with mock.patch.object(get_settings(), "picture_max_size_mb", 0):
            self.assertEqual(await self.put("albums", self.album_id, self.picture), 413)
            response = await self.client.put(f"/images/albums/{self.album_id}", content=stream_picture())
            self.assertEqual(response.status_code, 413)
        self.assertIsNone(await self.read_ref(Album, self.album_id, "cover"))
        self.assertEqual(self.list_work_files(), files)

    async def test_taking_the_picture_out_leaves_the_row_without_one(self) -> None:
        await self.put("albums", self.album_id, self.picture)

        response = await self.client.delete(f"/images/albums/{self.album_id}")
        self.assertEqual(response.status_code, 204)
        self.assertIsNone(await self.read_ref(Album, self.album_id, "cover"))
        self.assertEqual((await self.client.delete(f"/images/albums/{self.album_id}")).status_code, 204)

    async def test_without_library_edit_the_pictures_of_the_library_stay(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        self.assertEqual(await self.put("albums", self.album_id, self.picture), 403)
        self.assertEqual((await self.client.delete(f"/images/songs/{self.song_id}")).status_code, 403)

    async def test_a_row_that_does_not_exist_is_404(self) -> None:
        files = self.list_work_files()
        self.assertEqual(await self.put("albums", 999, self.picture), 404)
        self.assertEqual(await self.put("playlists", 999, self.picture), 404)
        self.assertEqual((await self.client.delete("/images/artists/999")).status_code, 404)
        self.assertEqual(self.list_work_files(), files)

    async def test_the_picture_of_a_playlist_is_for_its_editors_and_seen_by_who_sees_it(self) -> None:
        # Its editor does not edit the library: a playlist is its own
        maker_id = await self.create_user("maker", [Permission.LIBRARY_VIEW])
        reader_id = await self.create_user("reader", [Permission.LIBRARY_VIEW])
        await self.create_user("stranger", [Permission.LIBRARY_VIEW])
        playlist_id = await self.make_playlist([
            {"user_id": maker_id, "can_edit": True},
            {"user_id": reader_id, "can_edit": False},
        ])

        await self.log_in("maker")
        self.assertEqual(await self.put("playlists", playlist_id, self.picture), 204)
        name = (await self.read_ref(Playlist, playlist_id, "cover")).split("/")[-1]
        path = f"/images/playlists/{playlist_id}/{name}"

        await self.log_in("reader")
        self.assertEqual((await self.client.get(path)).status_code, 200)
        self.assertEqual(await self.put("playlists", playlist_id, self.picture), 403)
        self.assertEqual((await self.client.delete(f"/images/playlists/{playlist_id}")).status_code, 403)

        await self.log_in("stranger")
        self.assertEqual((await self.client.get(path)).status_code, 404)
        self.assertEqual(await self.put("playlists", playlist_id, self.picture), 404)

        await self.log_in("editor")
        self.assertEqual(await self.put("playlists", playlist_id, self.picture), 404)


if __name__ == "__main__":
    unittest.main()
