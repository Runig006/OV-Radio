import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.download_result import DownloadResult
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import make_external_id
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import DownloadWorker, get_download_worker

VIDEO_TYPE = "video.test"
MUSIC_TYPE = "music.test"
VIDEO_NAME = "fakevideo"
MUSIC_NAME = "fakemusic"
BOTH_NAME = "fakeboth"
THIRD_NAME = "fakethird"
FAILURE_TEXT = "The site is down"
BLOCK_TEXT = "The service refuses everything"


class FakeSharedModule(Module):
    # Downloads the sources of its types whose ref has its field: each key there is a song, known by its external id
    # whatever module saved it. Its error is raised before the song of the place error_at; the failed keys are songs it
    # cannot download and the missing ones are songs it does not list

    def __init__(self, source_types: list[str], field: str) -> None:
        self.source_types = source_types
        self.field = field
        self.asked: list[list[str]] = []
        self.cache_dirs: list[Path] = []
        self.error: Exception | None = None
        self.error_at = 0
        self.failed_keys: list[str] = []
        self.missing_keys: list[str] = []

    def list_resources_forms(self) -> list[dict[str, Any]]:
        forms = []
        for source_type in self.source_types:
            field = {
                "key": self.field,
                "type": "list",
            }
            form = {
                "type": source_type,
                "fields": [field],
            }
            forms.append(form)
        return forms

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        if self.field not in ref:
            raise InvalidRefError(f"No {self.field}")

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        if self.field not in source["ref"]:
            return False
        keys = source["ref"][self.field]
        self.asked.append(keys)
        self.cache_dirs.append(context.get_cache_dir())
        return self.iterate_songs(source["type"], keys, origin, context.session)

    async def iterate_songs(self, source_type: str, keys: list[str], origin: int,
                            session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(session)
        for place, key in enumerate(keys):
            if self.error is not None and place == self.error_at:
                raise self.error
            if key in self.missing_keys:
                continue
            songs = await song_service.find_songs_by_external_ids(source_type, "id", [key])
            if songs and songs[0].file_status != FileStatus.FAILED:
                yield songs[0], False
                continue
            file_status = FileStatus.PENDING
            if key in self.failed_keys:
                file_status = FileStatus.FAILED
            item = {
                "file_status": file_status,
            }
            if songs:
                item["id"] = songs[0].id
            else:
                item["title"] = key
                item["origin"] = origin
                item["info_status"] = InfoStatus.PENDING
                item["external_ids"] = [make_external_id(source_type, "id", key)]
            saved = await song_service.save([item])
            yield saved[0], file_status == FileStatus.PENDING


class TestSharedSources(DatabaseTestCase):
    # Several modules with the same type of source: one of videos, one of music, and one of both that asks for its own
    # field

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.video = await self.start_shared_module(VIDEO_NAME, [VIDEO_TYPE], "url", 10)
        self.music = await self.start_shared_module(MUSIC_NAME, [MUSIC_TYPE], "url", 20)
        self.both = await self.start_shared_module(BOTH_NAME, [VIDEO_TYPE, MUSIC_TYPE], "link", 30)
        await self.register_settings()

    # region Helpers

    async def start_shared_module(self, name: str, source_types: list[str], field: str, priority: int) -> FakeSharedModule:
        module = FakeSharedModule(source_types, field)
        await get_module_registry().start_module(self.add_module(name, module, priority))
        return module

    async def start_third_module(self) -> FakeSharedModule:
        return await self.start_shared_module(THIRD_NAME, [VIDEO_TYPE], "url", 40)

    async def stop_shared_module(self, name: str) -> None:
        await get_module_registry().stop_module(get_module_registry().modules_by_name[name])

    async def download_source(self, source_type: str, ref: dict[str, Any]) -> Work:
        # The import of the source and its download run once; answers the download
        source = {
            "type": source_type,
            "ref": ref,
            "options": {},
        }
        await get_download_worker().queue_source(source, None, None)
        await self.run_due_works(list(DownloadWorker.WORK_TYPES))
        async with session_factory() as session:
            statement = select(Work).where(Work.type == WorkType.DOWNLOAD)
            return (await session.scalars(statement)).one()

    async def read_titles(self, song_ids: list[int]) -> list[str]:
        title_by_id = {}
        async with session_factory() as session:
            for song in await SongService(session).find_by_ids(song_ids):
                title_by_id[song.id] = song.title
        return [title_by_id[song_id] for song_id in song_ids]

    async def assert_downloaded(self, work: Work, titles: list[str], downloaded_titles: list[str]) -> None:
        # The work ended well with those songs, in that order, and those downloaded
        self.assertIsNone(work.last_error)
        self.assertIsNotNone(work.ended_at)
        result = DownloadResult.from_payload(work.result)
        self.assertEqual(await self.read_titles([song.song_id for song in result.songs]), titles)
        self.assertEqual(await self.read_titles(result.downloaded_ids), downloaded_titles)

    async def find_file_status(self, source_type: str, key: str) -> int:
        async with session_factory() as session:
            return (await SongService(session).find_songs_by_external_ids(source_type, "id", [key]))[0].file_status

    # endregion

    # region The next module

    async def test_the_first_module_that_brings_every_song_ends_the_search(self) -> None:
        third = await self.start_third_module()

        work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b"]})

        await self.assert_downloaded(work, ["a", "b"], ["a", "b"])
        self.assertEqual(self.video.asked, [["a", "b"]])
        self.assertEqual(third.asked, [])

    async def test_a_ref_of_the_form_of_another_module_goes_to_that_module(self) -> None:
        for source_type in (VIDEO_TYPE, MUSIC_TYPE):
            await self.reset_database()
            await self.register_settings()

            work = await self.download_source(source_type, {"link": ["a"]})

            await self.assert_downloaded(work, ["a"], ["a"])
        self.assertEqual(self.both.asked, [["a"], ["a"]])
        self.assertEqual(self.video.asked, [])
        self.assertEqual(self.music.asked, [])

    async def test_a_module_that_fails_leaves_the_source_to_the_next_one(self) -> None:
        third = await self.start_third_module()
        for error in (RuntimeError(FAILURE_TEXT), PermanentError(FAILURE_TEXT), InvalidRefError(FAILURE_TEXT)):
            await self.reset_database()
            await self.register_settings()
            self.video.error = error

            with self.assertLogs("ov_radio.modules", level="WARNING") as logs:
                work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

            self.assertIn(FAILURE_TEXT, logs.output[0])
            await self.assert_downloaded(work, ["a"], ["a"])
        self.assertEqual(len(third.asked), 3)

    async def test_a_module_that_breaks_halfway_keeps_what_it_downloaded_and_the_next_one_goes_on(self) -> None:
        await self.start_third_module()
        self.video.error = RuntimeError(FAILURE_TEXT)
        self.video.error_at = 2

        work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b", "c", "d"]})

        await self.assert_downloaded(work, ["a", "b", "c", "d"], ["a", "b", "c", "d"])

    async def test_a_module_that_is_refused_is_blocked_and_the_next_one_downloads(self) -> None:
        third = await self.start_third_module()
        self.video.error = ModuleBlockedError(BLOCK_TEXT)

        with self.assertLogs("ov_radio.modules", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        await self.assert_downloaded(work, ["a"], ["a"])
        self.assertTrue(get_module_registry().blocks.is_module_blocked(VIDEO_NAME, None))
        self.assertEqual(third.asked, [["a"]])

    async def test_a_blocked_module_is_not_asked_and_the_next_one_downloads(self) -> None:
        await self.start_third_module()
        get_module_registry().blocks.register_refusal(VIDEO_NAME, None, 0, BLOCK_TEXT)

        work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        await self.assert_downloaded(work, ["a"], ["a"])
        self.assertEqual(self.video.asked, [])

    async def test_a_switched_off_module_does_not_hold_what_the_next_one_downloads(self) -> None:
        await self.start_third_module()
        await self.stop_shared_module(VIDEO_NAME)

        work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        await self.assert_downloaded(work, ["a"], ["a"])

    async def test_each_module_has_its_own_cache_dir(self) -> None:
        third = await self.start_third_module()
        self.video.error = RuntimeError(FAILURE_TEXT)

        await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        self.assertNotEqual(self.video.cache_dirs, third.cache_dirs)
        self.assertEqual(self.video.cache_dirs[0].parent, third.cache_dirs[0].parent)
        self.assertFalse(third.cache_dirs[0].parent.exists())

    # endregion

    # region Songs that fail

    async def test_the_songs_a_module_fails_are_downloaded_by_the_next_one(self) -> None:
        third = await self.start_third_module()
        self.video.failed_keys = ["b"]

        work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b", "c"]})

        await self.assert_downloaded(work, ["a", "b", "c"], ["a", "c", "b"])
        self.assertEqual(await self.find_file_status(VIDEO_TYPE, "b"), FileStatus.PENDING)
        self.assertEqual(third.asked, [["a", "b", "c"]])

    async def test_the_songs_the_next_module_does_not_list_stay_in_the_result(self) -> None:
        third = await self.start_third_module()
        self.video.failed_keys = ["b"]
        self.video.missing_keys = ["d"]
        third.missing_keys = ["a"]

        work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b", "c", "d"]})

        await self.assert_downloaded(work, ["a", "b", "c", "d"], ["a", "c", "b", "d"])

    async def test_a_song_every_module_fails_stays_failed_and_the_work_ends(self) -> None:
        third = await self.start_third_module()
        self.video.failed_keys = ["b"]
        third.failed_keys = ["b"]

        work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b"]})

        await self.assert_downloaded(work, ["a", "b"], ["a"])
        self.assertEqual(await self.find_file_status(VIDEO_TYPE, "b"), FileStatus.FAILED)

    async def test_what_a_module_brought_stays_when_the_next_one_cannot_go_on(self) -> None:
        third = await self.start_third_module()
        self.video.failed_keys = ["b", "c"]
        third.error_at = 2
        for error in (RuntimeError(FAILURE_TEXT), ModuleBlockedError(BLOCK_TEXT)):
            await self.reset_database()
            await self.register_settings()
            third.error = error

            work = await self.download_source(VIDEO_TYPE, {"url": ["a", "b", "c"]})

            await self.assert_downloaded(work, ["a", "b", "c"], ["a", "b"])
            self.assertEqual(await self.find_file_status(VIDEO_TYPE, "c"), FileStatus.FAILED)

    # endregion

    # region Nobody

    async def test_a_ref_nobody_takes_ends_the_work_with_why_of_each_module(self) -> None:
        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"other": ["a"]})

        self.assertEqual(work.last_error, "fakevideo: No url; fakeboth: No link")
        self.assertIsNotNone(work.ended_at)

    async def test_the_work_waits_for_a_block_before_it_counts_a_failure(self) -> None:
        third = await self.start_third_module()
        self.video.error = RuntimeError(FAILURE_TEXT)
        third.error = ModuleBlockedError(BLOCK_TEXT)

        work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        block = get_module_registry().blocks.find_block(THIRD_NAME, None)
        self.assertEqual(work.last_error, BLOCK_TEXT)
        self.assertEqual(work.run_at, block.blocked_until)
        self.assertEqual(work.attempts, 0)

    async def test_a_blocked_module_that_does_not_take_the_ref_holds_nothing(self) -> None:
        get_module_registry().blocks.register_refusal(VIDEO_NAME, None, 0, BLOCK_TEXT)
        self.both.error = RuntimeError(FAILURE_TEXT)

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"link": ["a"]})

        self.assertEqual(work.last_error, FAILURE_TEXT)
        self.assertEqual(work.attempts, 1)

    async def test_the_work_waits_for_a_switched_off_module_only_when_no_running_one_failed(self) -> None:
        third = await self.start_third_module()
        await self.stop_shared_module(VIDEO_NAME)
        third.error = RuntimeError(FAILURE_TEXT)

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})
        self.assertEqual(work.last_error, FAILURE_TEXT)
        self.assertEqual(work.attempts, 1)
        self.assertLess(work.run_at, PARKED_RUN_AT)

        await self.reset_database()
        await self.register_settings()
        await self.stop_shared_module(THIRD_NAME)
        work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})
        self.assertEqual(work.last_error, f"Module {VIDEO_NAME} is switched off")
        self.assertEqual(work.run_at, PARKED_RUN_AT)

    async def test_a_switched_off_module_that_does_not_take_the_ref_parks_nothing(self) -> None:
        await self.stop_shared_module(BOTH_NAME)

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"other": ["a"]})

        self.assertIsNotNone(work.ended_at)

    async def test_a_failure_with_retries_goes_before_one_without_them(self) -> None:
        third = await self.start_third_module()
        self.video.error = PermanentError("The video is gone")
        third.error = RuntimeError(FAILURE_TEXT)

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.download_source(VIDEO_TYPE, {"url": ["a"]})

        self.assertEqual(work.last_error, FAILURE_TEXT)
        self.assertIsNone(work.ended_at)

    # endregion
