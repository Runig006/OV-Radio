import json
import os
import tempfile
import unittest
from pathlib import Path

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.song_controller import SongController
from ov_radio.database import engine, session_factory
from ov_radio.models.base import Base
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.services.crud.song_service import SongService


class TestSongStatus(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await engine.dispose()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        # One song for each pair of statuses, in the order of the list below
        self.song_ids = await self.save_songs(
            [
                (FileStatus.PENDING, InfoStatus.PENDING),
                (FileStatus.PLACED, InfoStatus.TAGGED),
                (FileStatus.PLACED, InfoStatus.UNSURE),
                (FileStatus.ALTERED, InfoStatus.FAILED),
                (FileStatus.PLACED, InfoStatus.TAGGED),
                (FileStatus.FAILED, InfoStatus.PENDING),
            ],
        )

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def save_songs(self, statuses: list[tuple[int, int]]) -> list[int]:
        items = []
        for number, (file_status, info_status) in enumerate(statuses):
            item = {
                "title": f"Song {number}",
                "file_status": file_status,
                "info_status": info_status,
                "origin": SongOrigin.UPLOAD,
            }
            items.append(item)
        async with session_factory() as session:
            songs = await SongService(session).save(items)
        song_ids = []
        for song in songs:
            song_ids.append(song.id)
        return song_ids

    async def list_ids(self, filters: dict) -> list[int]:
        async with session_factory() as session:
            models, next_cursor, total = await SongService(session).list_models("", filters, None, "asc", None, 50)
        found_ids = []
        for model in models:
            found_ids.append(model.id)
        return found_ids

    async def find_song(self, song_id: int):
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return songs[0]

    async def test_file_statuses_filter(self) -> None:
        found = await self.list_ids({"file_statuses": [FileStatus.PLACED]})
        self.assertEqual([self.song_ids[1], self.song_ids[2], self.song_ids[4]], found)

    async def test_file_statuses_filter_with_several_values(self) -> None:
        found = await self.list_ids({"file_statuses": [FileStatus.PENDING, FileStatus.FAILED]})
        self.assertEqual([self.song_ids[0], self.song_ids[5]], found)

    async def test_info_statuses_filter(self) -> None:
        found = await self.list_ids({"info_statuses": [InfoStatus.TAGGED]})
        self.assertEqual([self.song_ids[1], self.song_ids[4]], found)

    async def test_info_statuses_filter_with_several_values(self) -> None:
        found = await self.list_ids({"info_statuses": [InfoStatus.PENDING, InfoStatus.UNSURE]})
        self.assertEqual([self.song_ids[0], self.song_ids[2], self.song_ids[5]], found)

    async def test_both_filters_must_match(self) -> None:
        filters = {
            "file_statuses": [FileStatus.PLACED],
            "info_statuses": [InfoStatus.TAGGED],
        }
        found = await self.list_ids(filters)
        self.assertEqual([self.song_ids[1], self.song_ids[4]], found)

    async def test_both_filters_with_no_common_song(self) -> None:
        filters = {
            "file_statuses": [FileStatus.ALTERED],
            "info_statuses": [InfoStatus.PENDING],
        }
        found = await self.list_ids(filters)
        self.assertEqual([], found)

    async def test_empty_status_list_matches_nothing(self) -> None:
        found = await self.list_ids({"info_statuses": []})
        self.assertEqual([], found)

    async def test_old_statuses_filter_is_refused(self) -> None:
        with self.assertRaises(ValueError) as raised:
            await self.list_ids({"statuses": ["ready"]})
        self.assertIn("statuses", str(raised.exception))

    async def test_blocked_filter(self) -> None:
        await self.set_block_meta(self.song_ids[3], True)
        await self.set_block_meta(self.song_ids[5], True)
        found = await self.list_ids({"blocked": True})
        self.assertEqual([self.song_ids[3], self.song_ids[5]], found)

    async def test_saving_a_song_does_not_change_block_meta(self) -> None:
        blocked_id = self.song_ids[0]
        free_id = self.song_ids[1]
        await self.set_block_meta(blocked_id, True)
        items = [
            {"id": blocked_id, "title": "Changed"},
            {"id": free_id, "title": "Changed"},
        ]
        async with session_factory() as session:
            await SongController().save_models(items, session)
        self.assertTrue((await self.find_song(blocked_id)).block_meta)
        self.assertFalse((await self.find_song(free_id)).block_meta)

    async def test_block_meta_is_saved(self) -> None:
        song_id = self.song_ids[2]
        await self.set_block_meta(song_id, True)
        self.assertTrue((await self.find_song(song_id)).block_meta)
        await self.set_block_meta(song_id, False)
        self.assertFalse((await self.find_song(song_id)).block_meta)

    async def set_block_meta(self, song_id: int, block_meta: bool) -> None:
        items = [{"id": song_id, "block_meta": block_meta}]
        async with session_factory() as session:
            await SongService(session).save(items)


if __name__ == "__main__":
    unittest.main()
