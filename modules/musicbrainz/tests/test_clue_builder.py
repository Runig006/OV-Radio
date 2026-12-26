import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path

from ov_radio.database.sessions import session_factory
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import create_album, create_artist, create_song, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..matching import clue_builder

MODULE_DIR = Path(__file__).resolve().parents[1]


class TestClueBuilder(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Own Artist")

    async def build_clues(self, song_id: int) -> list[tuple[str, list[str], str | None]]:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            clues = clue_builder.build_song_clues(songs[0])
        found = []
        for clue in clues:
            found.append((clue.title, clue.artists, clue.album))
        return found

    async def test_a_song_with_artists_ignores_what_the_downloader_guessed(self) -> None:
        song_id = await create_song("Real Title", self.artist_id)
        info_hint = {
            "title": "Guessed - Title",
            "artists": ["Guessed Artist"],
        }
        await save_song_values(song_id, {"info_hint": info_hint})

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Real Title", ["Own Artist"], None)])

    async def test_a_song_without_artists_uses_the_hint(self) -> None:
        info_hint = {
            "title": "Guessed Title",
            "artists": ["Hint Artist"],
        }
        song_id = await create_song("Song Without", info_hint=info_hint)

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [
            ("Song Without", ["Hint Artist"], None),
            ("Guessed Title", ["Hint Artist"], None),
        ])

    async def test_the_primary_album_of_the_song_is_the_album_of_its_clues(self) -> None:
        album_id = await create_album("Own Album", self.artist_id, [])
        song_id = await create_song("Real Title", self.artist_id, album_id)

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Real Title", ["Own Artist"], "Own Album")])

    async def test_the_hint_album_is_the_album_of_a_song_without_its_own(self) -> None:
        info_hint = {
            "artists": ["Hint Artist"],
            "album": "Hint Album",
        }
        song_id = await create_song("Song Without", info_hint=info_hint)

        clues = await self.build_clues(song_id)

        self.assertEqual(clues, [("Song Without", ["Hint Artist"], "Hint Album")])


if __name__ == "__main__":
    unittest.main()
