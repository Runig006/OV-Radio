import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path

from ov_radio.database.sessions import session_factory
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_artist, create_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..tagging.links_saver import LinksSaver

MODULE_DIR = Path(__file__).resolve().parents[1]


class TestLinksSaver(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Genre Artist")

    async def genre_count(self, song_id: int) -> int:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return len(songs[0].genre_songs)

    async def test_a_blocked_song_gets_no_genres(self) -> None:
        blocked_id = await create_song("Blocked Genre", self.artist_id)
        free_id = await create_song("Free Genre", self.artist_id)
        await save_song_values(blocked_id, {"block_meta": True})

        async with session_factory() as session:
            await LinksSaver(session, "wikidata").save_genres({blocked_id: ["Rock"], free_id: ["Rock"]})

        self.assertEqual(await self.genre_count(blocked_id), 0)
        self.assertEqual(await self.genre_count(free_id), 1)


if __name__ == "__main__":
    unittest.main()
