from ov_radio.testing.test_environment import TEMP_DIR

import hashlib
import io
import shutil
import unittest
import uuid
import zipfile
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import httpx
from mutagen.oggopus import OggOpus
from sqlalchemy import select

from ov_radio.database.sessions import session_factory, worker_session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.user import Permission
from ov_radio.models.work import Work, WorkType
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files import song_stream
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.catalog_samples import build_ids_filter, create_artist, create_song, find_song, save_song_values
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

    async def prepare_download(self, list_filter: dict[str, Any]) -> httpx.Response:
        return await self.client.request("QUERY", "/songs/download/prepare", json={"filter": list_filter})

    async def download_with_ticket(self, ticket: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self.client.get("/songs/download", params={"ticket": ticket}, headers=headers)

    async def download_ids(self, song_ids: list[int]) -> httpx.Response:
        # The way the front does it: the filter of those ids is prepared, then the ticket is downloaded
        prepared = await self.prepare_download(build_ids_filter(song_ids))
        self.assertEqual(prepared.status_code, 200, prepared.text)
        return await self.download_with_ticket(prepared.json()["ticket"])

    async def test_one_song_downloads_as_its_file_and_its_ticket_can_be_used_again(self) -> None:
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])
        prepared = await self.prepare_download(build_ids_filter([self.song_id]))
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.assertEqual(prepared.json()["total"], 1)
        ticket = prepared.json()["ticket"]

        response = await self.download_with_ticket(ticket)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.headers["content-disposition"], "attachment; filename*=utf-8''Golpe%20maestro.opus")
        self.assertEqual(response.content, self.content)
        resumed = await self.download_with_ticket(ticket, {"Range": "bytes=10-19"})
        self.assertEqual(resumed.status_code, 206, resumed.text)
        self.assertEqual(resumed.content, self.content[10:20])

    async def test_several_songs_download_in_one_zip_in_the_order_of_the_sort(self) -> None:
        artist_id = await create_artist("Rogue")
        credited_id = await create_song("Golpe maestro", artist_id)
        await self.save_song_file(credited_id, "credited.opus", b"credited")
        twin_id = await create_song("Golpe maestro")
        await self.save_song_file(twin_id, "twin.opus", b"twin")

        response = await self.download_ids([twin_id, self.song_id, credited_id])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="OV-Radio.zip"')
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        self.assertIsNone(archive.testzip())
        self.assertEqual(archive.namelist(), ["_Unknown/Golpe maestro.opus", "Rogue/Golpe maestro.opus", "_Unknown/Golpe maestro (2).opus"])
        self.assertEqual(archive.read("_Unknown/Golpe maestro.opus"), self.content)
        self.assertEqual(archive.read("Rogue/Golpe maestro.opus"), b"credited")
        self.assertEqual(archive.read("_Unknown/Golpe maestro (2).opus"), b"twin")

    async def test_a_zip_is_read_in_batches_and_the_names_taken_carry_over_them(self) -> None:
        song_ids = []
        contents = []
        for title in ("Alpha", "Alpha", "Alpha", "Bravo", "Bravo"):
            song_id = await create_song(title)
            content = f"content {len(song_ids)}".encode()
            await self.save_song_file(song_id, f"batch-{len(song_ids)}.opus", content)
            song_ids.append(song_id)
            contents.append(content)
        list_filter = build_ids_filter(song_ids)
        list_filter["sort"] = "title"
        prepared = await self.prepare_download(list_filter)
        self.assertEqual(prepared.json()["total"], 5)
        page_limits = []
        list_models = SongService.list_models

        async def list_models_noting_the_limit(service: SongService, filter_read: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
            page_limits.append(page["limit"])
            return await list_models(service, filter_read, page)

        with patch.object(song_stream, "DOWNLOAD_BATCH_SIZE", 2), patch.object(SongService, "list_models", list_models_noting_the_limit):
            response = await self.download_with_ticket(prepared.json()["ticket"])

        self.assertEqual(response.status_code, 200, response.text)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        self.assertIsNone(archive.testzip())
        names = [
            "_Unknown/Alpha.opus",
            "_Unknown/Alpha (2).opus",
            "_Unknown/Alpha (3).opus",
            "_Unknown/Bravo.opus",
            "_Unknown/Bravo (2).opus",
        ]
        self.assertEqual(archive.namelist(), names)
        for index, name in enumerate(names):
            self.assertEqual(archive.read(name), contents[index])
        # The first song for the head of the download, then the three batches of two
        self.assertEqual(page_limits, [1, 2, 2, 2])

    async def test_the_songs_without_their_file_in_the_catalog_are_skipped(self) -> None:
        pending_id = await create_song("Pendiente")
        await self.save_song_file(pending_id, "pending.opus", b"pending")
        await save_song_values(pending_id, {"file_status": FileStatus.PENDING})

        response = await self.download_ids([self.song_id, pending_id])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/ogg")
        self.assertEqual(response.content, self.content)

    async def test_the_file_statuses_a_filter_asks_for_never_go_out_of_the_catalog(self) -> None:
        pending_id = await create_song("Pendiente")
        await self.save_song_file(pending_id, "pending.opus", b"pending")
        await save_song_values(pending_id, {"file_status": FileStatus.PENDING})
        list_filter = build_ids_filter([self.song_id, pending_id])
        list_filter["filters"]["file_statuses"] = [FileStatus.PENDING]
        self.assertEqual((await self.prepare_download(list_filter)).status_code, 422)

        list_filter["filters"]["file_statuses"] = [FileStatus.PENDING, FileStatus.PLACED, FileStatus.ALTERED]
        prepared = await self.prepare_download(list_filter)
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.assertEqual(prepared.json()["total"], 1)

    async def test_a_filter_that_matches_no_song_with_a_file_does_not_prepare_a_download(self) -> None:
        song_id = await create_song("Pendiente")
        await save_song_values(song_id, {"file_status": FileStatus.PENDING})
        for song_ids in ([song_id], [999999]):
            response = await self.prepare_download(build_ids_filter(song_ids))
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(song_stream.download_tickets, {})

    async def test_a_ticket_that_does_not_exist_is_404(self) -> None:
        response = await self.download_with_ticket("nothing")
        self.assertEqual(response.status_code, 404, response.text)

    async def test_the_ticket_of_another_user_is_404(self) -> None:
        prepared = await self.prepare_download(build_ids_filter([self.song_id]))
        self.assertEqual(prepared.status_code, 200, prepared.text)
        await self.log_in_with("listener", [Permission.LIBRARY_VIEW])

        response = await self.download_with_ticket(prepared.json()["ticket"])

        self.assertEqual(response.status_code, 404, response.text)

    async def test_a_ticket_expires_and_the_next_one_that_is_made_forgets_it(self) -> None:
        prepared = await self.prepare_download(build_ids_filter([self.song_id]))
        ticket = prepared.json()["ticket"]
        later = song_stream.time.monotonic() + song_stream.DOWNLOAD_TICKET_SECONDS + 1

        with patch.object(song_stream, "time") as fake_time:
            fake_time.monotonic.return_value = later
            expired = await self.download_with_ticket(ticket)
            self.assertEqual(expired.status_code, 404, expired.text)
            self.assertIn(ticket, song_stream.download_tickets)
            await self.prepare_download(build_ids_filter([self.song_id]))

        self.assertNotIn(ticket, song_stream.download_tickets)
        self.assertEqual(len(song_stream.download_tickets), 1)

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
