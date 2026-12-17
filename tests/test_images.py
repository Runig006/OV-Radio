from ov_radio.testing.test_environment import TEMP_DIR

import unittest

from ov_radio.database import session_factory
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.testing.catalog_samples import create_album, create_artist
from ov_radio.testing.http_test_case import HttpTestCase

# The local storage of the test environment
STORAGE_DIR = TEMP_DIR / "storage"
PICTURE_BYTES = b"RIFF fake webp"
COVER_KEY = "Artist (1)/Album (1)/cover/0123456789abcdef.webp"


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
        self.assertEqual((await self.client.get(f"/images/songs/{self.album_id}/x.webp")).status_code, 422)

    async def test_a_picture_whose_file_is_gone_is_404(self) -> None:
        await self.save_cover("Artist (1)/Album (1)/cover/gone.webp", None)
        self.assertEqual((await self.client.get(f"/images/albums/{self.album_id}/gone.webp")).status_code, 404)


if __name__ == "__main__":
    unittest.main()
