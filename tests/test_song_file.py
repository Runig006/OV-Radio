from ov_radio.testing.test_environment import TEMP_DIR

import hashlib
import io
import shutil
import unittest
import uuid
import zipfile
from decimal import Decimal

from mutagen.oggopus import OggOpus
from sqlalchemy import select

from ov_radio.database.sessions import session_factory, worker_session_factory
from ov_radio.models.song import Song
from ov_radio.models.user import Permission
from ov_radio.models.work import Work, WorkType
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.catalog_samples import create_artist, create_song, find_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase

# The local storage of the test environment
STORAGE_DIR = TEMP_DIR / "storage"

# Seconds a cut may be off: Opus is cut on its packets, of 20 ms
TOLERANCE_SECONDS = 0.1


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestSongFile(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])
        self.song_id = await create_song("Golpe maestro")
        self.key = f"songs-{uuid.uuid4().hex}/golpe.opus"
        self.path = STORAGE_DIR / self.key
        self.path.parent.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.path.parent, True)
        make_audio(self.path, ["-c:a", "libopus", "-metadata", "TITLE=Golpe maestro"], 10)
        self.content = self.path.read_bytes()
        values = {
            "file": "local://" + self.key,
            "size": len(self.content),
            "md5": hashlib.md5(self.content).hexdigest(),
        }
        await save_song_values(self.song_id, values)

    async def test_the_file_is_streamed_whole(self) -> None:
        response = await self.client.get(f"/songs/{self.song_id}/file")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertEqual(response.content, self.content)

    async def test_a_range_gives_those_bytes(self) -> None:
        response = await self.client.get(f"/songs/{self.song_id}/file", headers={"Range": "bytes=10-19"})
        self.assertEqual(response.status_code, 206, response.text)
        self.assertEqual(response.headers["content-range"], f"bytes 10-19/{len(self.content)}")
        self.assertEqual(response.content, self.content[10:20])

    async def test_a_song_without_file_is_404(self) -> None:
        song_id = await create_song("Nada")
        self.assertEqual((await self.client.get(f"/songs/{song_id}/file")).status_code, 404)
        self.assertEqual((await self.client.get("/songs/999999/file")).status_code, 404)

    async def save_song_file(self, song_id: int, name: str, content: bytes) -> None:
        # A file of the song next to the one of the setup, so it goes with it
        key = f"{self.path.parent.name}/{name}"
        (STORAGE_DIR / key).write_bytes(content)
        values = {
            "file": "local://" + key,
            "size": len(content),
            "md5": hashlib.md5(content).hexdigest(),
        }
        await save_song_values(song_id, values)

    async def test_one_song_downloads_as_its_file(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        response = await self.client.get("/songs/download", params={"ids": [self.song_id]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.headers["content-disposition"], "attachment; filename*=utf-8''Golpe%20maestro.opus")
        self.assertEqual(response.content, self.content)

    async def test_several_songs_download_in_one_zip_in_the_order_asked(self) -> None:
        artist_id = await create_artist("Rogue")
        credited_id = await create_song("Golpe maestro", artist_id)
        await self.save_song_file(credited_id, "credited.opus", b"credited")
        twin_id = await create_song("Golpe maestro")
        await self.save_song_file(twin_id, "twin.opus", b"twin")

        ids = [twin_id, self.song_id, credited_id, twin_id]
        response = await self.client.get("/songs/download", params={"ids": ids})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="OV-Radio.zip"')
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        self.assertIsNone(archive.testzip())
        self.assertEqual(archive.namelist(), ["Golpe maestro.opus", "Golpe maestro (2).opus", "Rogue - Golpe maestro.opus"])
        self.assertEqual(archive.read("Golpe maestro.opus"), b"twin")
        self.assertEqual(archive.read("Golpe maestro (2).opus"), self.content)
        self.assertEqual(archive.read("Rogue - Golpe maestro.opus"), b"credited")

    async def test_a_song_without_its_file_in_the_catalog_does_not_download(self) -> None:
        song_id = await create_song("Nada")
        response = await self.client.get("/songs/download", params={"ids": [self.song_id, song_id]})
        self.assertEqual(response.status_code, 422, response.text)
        response = await self.client.get("/songs/download", params={"ids": [999999]})
        self.assertEqual(response.status_code, 404, response.text)

    async def test_a_cut_leaves_only_its_part_and_measures_the_song_again(self) -> None:
        response = await self.client.post("/songs/cut", json={"id": self.song_id, "start_ms": 2000, "end_ms": 7500})
        self.assertEqual(response.status_code, 204, response.text)

        audio = OggOpus(self.path)
        self.assertAlmostEqual(audio.info.length, 5.5, delta=TOLERANCE_SECONDS)
        self.assertEqual(audio.tags["TITLE"], ["Golpe maestro"])
        content = self.path.read_bytes()
        song = await find_song(self.song_id)
        self.assertEqual(song.size, len(content))
        self.assertEqual(song.md5, hashlib.md5(content).hexdigest())
        self.assertAlmostEqual(song.duration, 5.5, delta=0.05)
        self.assertEqual(list((self.path.parent / ".tmp").iterdir()), [])

    async def test_a_cut_takes_the_gain_out_and_asks_only_for_the_loudness(self) -> None:
        values = {
            "replaygain_track_gain": Decimal("-5.20"),
            "replaygain_track_peak": Decimal("0.5"),
        }
        await save_song_values(self.song_id, values)

        response = await self.client.post("/songs/cut", json={"id": self.song_id, "start_ms": 2000, "end_ms": 7500})
        self.assertEqual(response.status_code, 204, response.text)

        song = await find_song(self.song_id)
        self.assertIsNone(song.replaygain_track_gain)
        self.assertIsNone(song.replaygain_track_peak)
        async with session_factory() as session:
            works = (await session.scalars(select(Work).where(Work.type == WorkType.META))).all()
        self.assertEqual([work.payload for work in works], [{"song_ids": [self.song_id], "modules": ["loudness"]}])

    async def test_the_gain_is_saved_by_hand(self) -> None:
        response = await self.client.post("/songs/save", json=[{"id": self.song_id, "replaygain_track_gain": -5.2}])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await find_song(self.song_id)).replaygain_track_gain, Decimal("-5.20"))

    async def test_a_gain_that_is_not_a_number_of_db_is_not_saved(self) -> None:
        for gain in ("loud", True, None, 61, -61):
            response = await self.client.post("/songs/save", json=[{"id": self.song_id, "replaygain_track_gain": gain}])
            self.assertEqual(response.status_code, 422, response.text)
        self.assertIsNone((await find_song(self.song_id)).replaygain_track_gain)

    async def test_a_wrong_cut_leaves_the_file_as_it_was(self) -> None:
        for start_ms, end_ms in ((5000, 5000), (20000, 30000)):
            body = {
                "id": self.song_id,
                "start_ms": start_ms,
                "end_ms": end_ms,
            }
            response = await self.client.post("/songs/cut", json=body)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.path.read_bytes(), self.content)

    async def test_a_listener_cannot_cut(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        response = await self.client.post("/songs/cut", json={"id": self.song_id, "start_ms": 0, "end_ms": 1000})
        self.assertEqual(response.status_code, 403, response.text)


class TestRetagSongs(HttpTestCase):

    async def create_placed_song(self, title: str) -> int:
        # A song with a file in the catalog; the file is set without the tracker, so the song stays PLACED
        song_id = await create_song(title)
        async with worker_session_factory() as session:
            song = await session.get(Song, song_id)
            song.file = f"local://{title}.opus"
            await session.commit()
        return song_id

    async def test_every_placed_song_with_a_file_is_queued_by_a_user_who_manages_the_settings(self) -> None:
        await self.log_in_with("retagger", [Permission.SETTINGS_MANAGE])
        await self.create_placed_song("First")
        await self.create_placed_song("Second")
        await create_song("Without file")

        response = await self.client.post("/songs/retag")

        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {"queued": 2})

    async def test_retag_needs_the_permission_to_manage_the_settings(self) -> None:
        # Neither editing the library nor managing the users is enough
        await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT, Permission.USERS_MANAGE])
        response = await self.client.post("/songs/retag")
        self.assertEqual(response.status_code, 403, response.text)


if __name__ == "__main__":
    unittest.main()
