import ov_radio.testing.test_environment  # noqa: F401

import unittest
from datetime import datetime
from pathlib import Path

from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.testing.catalog_samples import create_artist, create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.module_test_case import ModuleTestCase

from ..tagging.song_merger import SongMerger

MODULE_DIR = Path(__file__).resolve().parents[1]
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
RECORDING_ID = "33333333-3333-3333-3333-333333333333"


class TestSongMerger(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.artist_id = await create_artist("Merge Artist")

    async def test_choose_kept_keeps_the_blocked_one(self) -> None:
        older = Song(id=1, created_at=datetime(2020, 1, 1), block_meta=False, file_status=FileStatus.PLACED)
        newer = Song(id=2, created_at=datetime(2021, 1, 1), block_meta=True, file_status=FileStatus.PENDING)
        async with session_factory() as session:
            merger = SongMerger(session, "musicbrainz", self.module.module_comments)
            kept, removed = merger.choose_kept(older, newer)
        self.assertIs(kept, newer)
        self.assertIs(removed, older)

    async def test_two_blocked_songs_are_not_merged(self) -> None:
        stored_id = "recording:" + RECORDING_ID
        recording = make_external_id(MUSICBRAINZ_PROVIDER, stored_id)
        holder_id = await create_song("Holder", self.artist_id, external_ids=[recording])
        song_id = await create_song("Blocked Copy", self.artist_id)
        await save_song_values(holder_id, {"block_meta": True})
        await save_song_values(song_id, {"block_meta": True})

        async with session_factory() as session:
            await SongMerger(session, "musicbrainz", self.module.module_comments).merge_song(song_id, stored_id)

        song = await find_song(song_id)
        self.assertIsNone(song.module_comments)
        self.assertIsNone(song.deleted_at)
        holder = await find_song(holder_id)
        self.assertIsNone(holder.deleted_at)
        self.assertIsNone(holder.module_comments)


if __name__ == "__main__":
    unittest.main()
