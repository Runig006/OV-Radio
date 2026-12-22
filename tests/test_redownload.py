import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.library.song_controller import SongController
from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

FAKE_NAME = "fakesong"
FAKE_SOURCE_TYPE = "fakesong.example"
FAKE_KEY = "fakesong.test"
OTHER_KEY = "other.test"
FAKE_ID = "abc"
PLACED_REF = "local://Artist/Song.opus"
STAGED_REF = "temp://new.opus"
FAILURE_TEXT = "Fake download failed"

# What the fake module does with the song it finds REQUESTED
DOWNLOADS = "downloads"
FAILS_QUIETLY = "fails quietly"
RAISES = "raises"
HANGS = "hangs"


class FakeSongModule(Module):
    # Builds the source of a song from its key and downloads the song it finds REQUESTED: the new file is a staged ref;
    # or it saves the song FAILED with why in its comment, then yields it without a download or raises the error
    # (a PermanentError when that is for good); or it saves the song DOWNLOADING and waits until it is cancelled
    SOURCE_TYPES = (FAKE_SOURCE_TYPE,)
    EXTERNAL_KEYS = {
        FAKE_KEY: {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://fake.test/{id}",
                },
            },
            "icon": "fa-solid fa-music",
        },
    }

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, str]] = []
        self.mode = DOWNLOADS
        self.failure_class: type[Exception] = RuntimeError
        self.started = asyncio.Event()

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    def build_song_source(self, provider: str, key_type: str, external_id: str) -> dict[str, Any]:
        ref = {
            "id": external_id,
        }
        source = {
            "type": FAKE_SOURCE_TYPE,
            "ref": ref,
            "options": {},
        }
        return source

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        return self.yield_requested_song(source["ref"]["id"], session)

    async def yield_requested_song(self, external_id: str, session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        songs = await SongService(session).find_songs_by_external_ids(FAKE_KEY, "id", [external_id])
        song = songs[0]
        self.calls.append((song.id, FAKE_KEY, external_id))
        if self.mode == HANGS:
            await SongService(session).save([{"id": song.id, "file_status": FileStatus.DOWNLOADING}])
            self.started.set()
            await asyncio.Event().wait()
        if self.mode == RAISES:
            item = {
                "id": song.id,
                "file_status": FileStatus.FAILED,
                "module_comments": self.module_comments.build_module_comments(song, FAILURE_TEXT),
            }
            await SongService(session).save([item])
            raise self.failure_class(FAILURE_TEXT)
        if self.mode == FAILS_QUIETLY:
            item = {
                "id": song.id,
                "file_status": FileStatus.FAILED,
                "module_comments": self.module_comments.build_module_comments(song, FAILURE_TEXT),
            }
            saved = await SongService(session).save([item])
            yield saved[0], False
            return
        item = {
            "id": song.id,
            "file": STAGED_REF,
            "file_status": FileStatus.PENDING,
        }
        saved = await SongService(session).save([item])
        yield saved[0], True


class TestRedownload(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeSongModule()
        self.loaded = self.add_module(FAKE_NAME, self.module)
        await get_module_registry().start_module(self.loaded)
        await self.register_settings()
        external_ids = [make_external_id(OTHER_KEY, "id", "other"), make_external_id(FAKE_KEY, "id", FAKE_ID)]
        self.song_id = await create_song("Song", external_ids=external_ids)
        await save_song_values(self.song_id, {"file": PLACED_REF})

    # region Helpers

    async def list_downloads(self, song_ids: list[int]) -> list[dict[str, Any]]:
        async with session_factory() as session:
            return await SongController().list_song_downloads(ids=song_ids, session=session)

    async def queue_redownload(self, song_ids: list[int], module: str) -> dict[str, int]:
        async with session_factory() as session:
            return await SongController().queue_redownload(ids=song_ids, module=module, session=session)

    async def find_works(self, work_type: WorkType) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([work_type], [], 50)

    async def run_redownload(self) -> None:
        await self.queue_redownload([self.song_id], FAKE_NAME)
        works = await self.find_works(WorkType.REDOWNLOAD)
        await get_download_worker().run_work(works[0].id)

    # endregion

    async def test_the_running_module_with_a_key_of_a_song_is_offered_with_its_count(self) -> None:
        other_id = await create_song("Other", external_ids=[make_external_id(OTHER_KEY, "id", "another")])

        downloads = await self.list_downloads([self.song_id, other_id])

        expected = {
            "module": FAKE_NAME,
            "count": 1,
        }
        self.assertEqual(downloads, [expected])

    async def test_a_missing_song_fails_the_call(self) -> None:
        with self.assertRaisesRegex(LookupError, "999999"):
            await self.list_downloads([self.song_id, 999999])

    async def test_a_switched_off_module_is_not_offered(self) -> None:
        await get_module_registry().stop_module(self.loaded)

        self.assertEqual(await self.list_downloads([self.song_id]), [])
        self.assertEqual(await self.queue_redownload([self.song_id], FAKE_NAME), {"queued": 0, "skipped": 1})

    async def test_the_songs_the_module_cannot_download_are_skipped(self) -> None:
        other_id = await create_song("Other", external_ids=[make_external_id(OTHER_KEY, "id", "another")])

        answer = await self.queue_redownload([self.song_id, other_id], FAKE_NAME)

        self.assertEqual(answer, {"queued": 1, "skipped": 1})
        works = await self.find_works(WorkType.REDOWNLOAD)
        self.assertEqual([work.payload["song_id"] for work in works], [self.song_id])

    async def test_the_same_redownload_is_queued_once(self) -> None:
        first = await self.queue_redownload([self.song_id], FAKE_NAME)
        second = await self.queue_redownload([self.song_id], FAKE_NAME)

        self.assertEqual(first, {"queued": 1, "skipped": 0})
        self.assertEqual(second, {"queued": 0, "skipped": 1})
        self.assertEqual(len(await self.find_works(WorkType.REDOWNLOAD)), 1)

    async def test_the_song_gets_the_new_file_and_goes_to_meta(self) -> None:
        await self.run_redownload()

        song = await find_song(self.song_id)
        self.assertEqual(self.module.calls, [(self.song_id, FAKE_KEY, FAKE_ID)])
        self.assertEqual(song.file, STAGED_REF)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(await self.find_works(WorkType.REDOWNLOAD), [])
        meta_works = await self.find_works(WorkType.META)
        self.assertEqual(meta_works[0].payload["song_ids"], [self.song_id])

    async def test_a_song_left_failed_without_a_raise_ends_the_work_with_an_error(self) -> None:
        self.module.mode = FAILS_QUIETLY

        await self.run_redownload()

        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        works = await self.find_works(WorkType.REDOWNLOAD)
        self.assertEqual(works[0].last_error, f"Song {self.song_id} was not downloaded again")
        self.assertEqual(await self.find_works(WorkType.META), [])

    async def test_a_failed_download_leaves_the_old_file_and_its_status(self) -> None:
        self.module.mode = RAISES

        await self.run_redownload()

        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        works = await self.find_works(WorkType.REDOWNLOAD)
        self.assertEqual(works[0].last_error, FAILURE_TEXT)
        self.assertEqual(works[0].attempts, 1)
        self.assertEqual(await self.find_works(WorkType.META), [])

    async def test_a_permanent_failure_is_given_up_at_once(self) -> None:
        self.module.mode = RAISES
        self.module.failure_class = PermanentError

        with self.assertLogs("ov_radio", level="ERROR"):
            await self.run_redownload()

        song = await find_song(self.song_id)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        self.assertEqual(await self.find_works(WorkType.REDOWNLOAD), [])

    async def test_a_cancelled_download_gives_the_song_its_file_and_its_status_back(self) -> None:
        # The pause of the downloads cancels the running works; the song is not left REQUESTED for the clean to fail it
        self.module.mode = HANGS
        task = asyncio.create_task(self.run_redownload())
        await asyncio.wait_for(self.module.started.wait(), 10)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(await get_download_worker().fail_downloading_songs("Download interrupted"), 0)
        self.assertEqual((await find_song(self.song_id)).file_status, FileStatus.ALTERED)

    async def test_the_clean_keeps_the_old_file_of_a_download_cut_short_and_fails_the_rest(self) -> None:
        # What a stopped app leaves: the song downloaded again, with its old file, and a new one without any
        await save_song_values(self.song_id, {"file_status": FileStatus.DOWNLOADING})
        new_id = await create_song("New")
        await save_song_values(new_id, {"file_status": FileStatus.REQUESTED})

        with self.assertLogs("ov_radio", level="ERROR"):
            failed = await get_download_worker().fail_downloading_songs("Download interrupted")

        self.assertEqual(failed, 1)
        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual((await find_song(new_id)).file_status, FileStatus.FAILED)
