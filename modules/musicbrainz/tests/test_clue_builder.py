import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path

from ov_radio.database import session_factory
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_artist, create_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..matching import clue_builder

MODULE_DIR = Path(__file__).resolve().parents[1]


class TestClueBuilder(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Own Artist")

    async def build_clues(self, song_id: int) -> list[tuple[str, list[str]]]:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            clues = clue_builder.build_song_clues(songs[0])
        found = []
        for clue in clues:
            found.append((clue.title, clue.artists))
        return found

    async def test_a_song_with_artists_ignores_what_the_downloader_guessed(self) -> None:
        song_id = await create_song("Real Title", self.artist_id)
        info_hint = {
            "title": "Guessed - Title",
            "artists": ["Guessed Artist"],
        }
        await save_song_values(song_id, {"info_hint": info_hint})

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Real Title", ["Own Artist"])])

    async def test_a_song_without_artists_uses_the_hint(self) -> None:
        info_hint = {
            "title": "Guessed Title",
            "artists": ["Hint Artist"],
        }
        song_id = await create_song("Song Without", info_hint=info_hint)

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Song Without", ["Hint Artist"]), ("Guessed Title", ["Hint Artist"])])


if __name__ == "__main__":
    unittest.main()
