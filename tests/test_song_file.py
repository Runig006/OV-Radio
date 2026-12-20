from ov_radio.testing.test_environment import TEMP_DIR

import hashlib
import shutil
import unittest
import uuid

from mutagen.oggopus import OggOpus

from ov_radio.models.user import Permission
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.catalog_samples import create_song, find_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase

# The local storage of the test environment
STORAGE_DIR = TEMP_DIR / "storage"

# Seconds a cut may be off: Opus is cut on its packets, of 20 ms
TOLERANCE_SECONDS = 0.1


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestSongFile(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_MANAGE])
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
        self.assertEqual(song.duration, 6)
        self.assertEqual(list((self.path.parent / ".tmp").iterdir()), [])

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


if __name__ == "__main__":
    unittest.main()
