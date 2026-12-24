import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.library.song_controller import SongController
from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.user import User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

FAKE_NAME = "fakesong"
SECOND_NAME = "fakesecond"
FAKE_KEY = "fakesong.test"
SECOND_KEY = "fakesecond.test"
OTHER_KEY = "other.test"
UNRELATED_KEY = "unrelated.test"
PLACED_REF = "local://Artist/Song.opus"
STAGED_REF = "temp://new.opus"
FAILURE_TEXT = "Fake download failed"
BLOCK_TEXT = "The service refuses everything"

# What the fake module does with a song it takes
DOWNLOADS = "downloads"
NEEDS_NONE = "needs none"
FAILS_QUIETLY = "fails quietly"
RAISES = "raises"
HANGS = "hangs"
REFUSES = "refuses"


class FakeSongModule(Module):
    # Takes the songs that have an external id of its key, whatever their status, and does with each what its mode says:
    # downloads it (a staged ref), yields it without a download, saves it FAILED with why in its comment and yields it or
    # raises the error (a PermanentError when that is for good), saves it DOWNLOADING and waits until it is cancelled, or
    # saves it REQUESTED with the comment and raises the refusal of the service. The mode is the one of the external id

    def __init__(self, key: str) -> None:
        self.key = key
        self.EXTERNAL_KEYS = {
            key: {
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
        self.offered: list[list[int]] = []
        self.downloaded: list[int] = []
        self.modes: dict[str, str] = {}
        self.failure_class: type[Exception] = RuntimeError
        self.started = asyncio.Event()

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    async def download_songs(self, song_ids: list[int], call: ModuleCall,
                             cache_dir: Path) -> bool | AsyncIterator[tuple[Song, bool]]:
        self.offered.append(list(song_ids))
        external_id_by_song_id = {}
        for song in await SongService(call.session).find_by_ids(song_ids):
            for external_id in song.external_ids:
                if external_id.provider == self.key:
                    external_id_by_song_id[song.id] = external_id.external_id
        own_ids = []
        for song_id in song_ids:
            if song_id in external_id_by_song_id:
                own_ids.append(song_id)
        if not own_ids:
            return False
        return self.yield_songs(own_ids, external_id_by_song_id, call.session)

    async def yield_songs(self, own_ids: list[int], external_id_by_song_id: dict[int, str],
                          session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(session)
        for song_id in own_ids:
            song = (await song_service.find_by_ids([song_id]))[0]
            mode = self.modes.get(external_id_by_song_id[song_id], DOWNLOADS)
            if mode == NEEDS_NONE:
                yield song, False
                continue
            if mode == HANGS:
                item = {
                    "id": song_id,
                    "file_status": FileStatus.DOWNLOADING,
                }
                await song_service.save([item])
                self.started.set()
                await asyncio.Event().wait()
            if mode == REFUSES:
                item = {
                    "id": song_id,
                    "file_status": FileStatus.REQUESTED,
                    "module_comments": self.module_comments.build_module_comments(song, BLOCK_TEXT),
                }
                await song_service.save([item])
                raise ModuleBlockedError(BLOCK_TEXT)
            if mode == RAISES:
                item = {
                    "id": song_id,
                    "file_status": FileStatus.FAILED,
                    "module_comments": self.module_comments.build_module_comments(song, FAILURE_TEXT),
                }
                await song_service.save([item])
                raise self.failure_class(FAILURE_TEXT)
            if mode == FAILS_QUIETLY:
                item = {
                    "id": song_id,
                    "file_status": FileStatus.FAILED,
                    "module_comments": self.module_comments.build_module_comments(song, FAILURE_TEXT),
                }
                saved = await song_service.save([item])
                yield saved[0], False
                continue
            item = {
                "id": song_id,
                "file": STAGED_REF,
                "file_status": FileStatus.PENDING,
            }
            saved = await song_service.save([item])
            self.downloaded.append(song_id)
            yield saved[0], True


class TestSongDownload(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeSongModule(FAKE_KEY)
        self.loaded = self.add_module(FAKE_NAME, self.module, priority=10)
        await get_module_registry().start_module(self.loaded)
        await self.register_settings()
        external_ids = [make_external_id(OTHER_KEY, "id", "other"), make_external_id(FAKE_KEY, "id", "abc")]
        self.song_id = await create_song("Song", external_ids=external_ids)
        await save_song_values(self.song_id, {"file": PLACED_REF})

    # region Helpers

    async def add_second_module(self, is_running: bool) -> FakeSongModule:
        second = FakeSongModule(SECOND_KEY)
        loaded = self.add_module(SECOND_NAME, second, priority=20)
        if is_running:
            await get_module_registry().start_module(loaded)
        return second

    async def create_placed_song(self, title: str, key: str, external_id: str) -> int:
        song_id = await create_song(title, external_ids=[make_external_id(key, "id", external_id)])
        await save_song_values(song_id, {"file": PLACED_REF})
        return song_id

    def build_caller(self) -> User:
        return User(id=1, name="caller", password="test", permissions=[])

    async def queue_redownload(self, song_ids: list[int]) -> dict[str, int]:
        async with session_factory() as session:
            return await SongController().queue_redownload(ids=song_ids, session=session, user=self.build_caller())

    def build_answer(self, queued: int, skipped: int) -> dict[str, int]:
        return {
            "queued": queued,
            "skipped": skipped,
        }

    async def find_works(self, work_type: WorkType) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([work_type], [], 50)

    async def find_work_payloads(self) -> list[list[int]]:
        payloads = []
        for work in await self.find_works(WorkType.SONG_DOWNLOAD):
            payloads.append(work.payload["song_ids"])
        return payloads

    async def find_meta_packs(self) -> list[list[int]]:
        packs = []
        for work in await self.find_works(WorkType.META):
            packs.append(work.payload["song_ids"])
        return packs

    async def find_status(self, song_id: int) -> int:
        return (await find_song(song_id)).file_status

    async def queue_and_run(self, song_ids: list[int]) -> int:
        await get_download_worker().queue_songs(song_ids, None)
        works = await self.find_works(WorkType.SONG_DOWNLOAD)
        await get_download_worker().run_work(works[0].id)
        return works[0].id

    async def run_one_song(self) -> int:
        return await self.queue_and_run([self.song_id])

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            return await session.get(Work, work_id)

    # endregion

    # region Queueing

    async def test_a_switched_off_module_does_not_take_the_song_in_the_route(self) -> None:
        await get_module_registry().stop_module(self.loaded)

        self.assertEqual(await self.queue_redownload([self.song_id]), self.build_answer(0, 1))
        self.assertEqual(await self.find_work_payloads(), [])

    async def test_a_missing_song_fails_the_route(self) -> None:
        with self.assertRaisesRegex(LookupError, "999999"):
            await self.queue_redownload([self.song_id, 999999])

    async def test_the_route_skips_the_songs_no_module_can_download(self) -> None:
        other_id = await create_song("Other", external_ids=[make_external_id(OTHER_KEY, "id", "another")])

        answer = await self.queue_redownload([self.song_id, other_id])

        self.assertEqual(answer, self.build_answer(1, 1))
        self.assertEqual(await self.find_work_payloads(), [[self.song_id]])

    async def test_the_route_queues_the_songs_of_every_running_module_in_one_work(self) -> None:
        await self.add_second_module(True)
        second_id = await self.create_placed_song("Second", SECOND_KEY, "second")

        answer = await self.queue_redownload([self.song_id, second_id])

        self.assertEqual(answer, self.build_answer(2, 0))
        self.assertEqual(await self.find_work_payloads(), [[self.song_id, second_id]])

    async def test_the_same_song_is_queued_once(self) -> None:
        first = await self.queue_redownload([self.song_id])
        second = await self.queue_redownload([self.song_id])

        self.assertEqual(first, self.build_answer(1, 0))
        self.assertEqual(second, self.build_answer(0, 1))
        self.assertEqual(len(await self.find_works(WorkType.SONG_DOWNLOAD)), 1)

    async def test_a_song_inside_another_pack_is_not_queued_twice(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        await self.queue_redownload([self.song_id, second_id])

        answer = await self.queue_redownload([second_id, third_id])

        self.assertEqual(answer, self.build_answer(1, 1))
        self.assertEqual(await self.find_work_payloads(), [[self.song_id, second_id], [third_id]])

    async def test_the_songs_are_queued_in_packs_of_the_pack_size(self) -> None:
        await self.save_setting("downloads.pack_size", 2)
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")

        queued_ids = await get_download_worker().queue_songs([self.song_id, second_id, third_id, second_id], None)

        self.assertEqual(queued_ids, [self.song_id, second_id, third_id])
        self.assertEqual(await self.find_work_payloads(), [[self.song_id, second_id], [third_id]])

    # endregion

    # region Download

    async def test_the_song_gets_the_new_file_and_goes_to_meta(self) -> None:
        await self.run_one_song()

        song = await find_song(self.song_id)
        self.assertEqual(self.module.offered, [[self.song_id]])
        self.assertEqual(song.file, STAGED_REF)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(await self.find_works(WorkType.SONG_DOWNLOAD), [])
        self.assertEqual(await self.find_meta_packs(), [[self.song_id]])

    async def test_the_work_of_a_song_is_of_the_user_that_asked_for_it(self) -> None:
        await get_download_worker().queue_songs([self.song_id], None)

        works = await self.find_works(WorkType.SONG_DOWNLOAD)

        self.assertIsNone(works[0].user_id)
        self.assertEqual(works[0].payload, {"song_ids": [self.song_id]})

    async def test_a_song_that_needs_no_download_leaves_the_work_and_does_not_go_to_meta(self) -> None:
        self.module.modes["abc"] = NEEDS_NONE
        status = await self.find_status(self.song_id)

        await self.run_one_song()

        self.assertEqual(await self.find_works(WorkType.SONG_DOWNLOAD), [])
        self.assertEqual(await self.find_meta_packs(), [])
        self.assertEqual(await self.find_status(self.song_id), status)

    async def test_a_pack_is_taken_by_the_first_module_for_some_songs_and_the_next_for_the_rest(self) -> None:
        second = await self.add_second_module(True)
        second_id = await self.create_placed_song("Second", SECOND_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")

        await self.queue_and_run([self.song_id, second_id, third_id])

        self.assertEqual(self.module.offered, [[self.song_id, second_id, third_id]])
        self.assertEqual(second.offered, [[second_id]])
        self.assertEqual(self.module.downloaded, [self.song_id, third_id])
        self.assertEqual(second.downloaded, [second_id])
        self.assertEqual(await self.find_works(WorkType.SONG_DOWNLOAD), [])
        self.assertEqual(await self.find_meta_packs(), [[self.song_id, third_id], [second_id]])

    async def test_the_songs_go_to_meta_in_packs_of_the_pack_size(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        await get_download_worker().queue_songs([self.song_id, second_id, third_id], None)
        await self.save_setting("downloads.pack_size", 2)

        works = await self.find_works(WorkType.SONG_DOWNLOAD)
        await get_download_worker().run_work(works[0].id)

        self.assertEqual(await self.find_meta_packs(), [[self.song_id, second_id], [third_id]])

    async def test_a_song_nobody_takes_is_dropped_with_an_error_and_the_others_are_downloaded(self) -> None:
        other_id = await create_song("Other", external_ids=[make_external_id(OTHER_KEY, "id", "another")])

        with self.assertLogs("ov_radio", level="ERROR") as logs:
            work_id = await self.queue_and_run([other_id, self.song_id])

        self.assertIn(f"[{other_id}]", logs.output[0])
        self.assertEqual(self.module.downloaded, [self.song_id])
        self.assertIsNone(await self.find_work(work_id))
        self.assertEqual(await self.find_meta_packs(), [[self.song_id]])

    async def test_a_switched_off_module_parks_only_its_songs(self) -> None:
        second = await self.add_second_module(False)
        waiting_id = await self.create_placed_song("Waiting", SECOND_KEY, "waiting")
        other_id = await create_song("Other", external_ids=[make_external_id(OTHER_KEY, "id", "another")])
        waiting_status = await self.find_status(waiting_id)

        with self.assertLogs("ov_radio", level="ERROR") as logs:
            work_id = await self.queue_and_run([self.song_id, waiting_id, other_id])

        self.assertIn(f"[{other_id}]", logs.output[0])
        work = await self.find_work(work_id)
        self.assertEqual(work.payload, {"song_ids": [waiting_id]})
        self.assertEqual(work.run_at, PARKED_RUN_AT)
        self.assertEqual(work.last_error, f"Module {SECOND_NAME} is switched off")
        self.assertEqual(work.attempts, 0)
        self.assertEqual(second.offered, [])
        self.assertEqual(self.module.downloaded, [self.song_id])
        self.assertEqual(await self.find_meta_packs(), [[self.song_id]])
        self.assertEqual(await self.find_status(waiting_id), waiting_status)

    async def test_a_song_of_a_switched_off_module_taken_by_a_running_one_is_not_parked(self) -> None:
        second = await self.add_second_module(False)
        song_id = await create_song("Both", external_ids=[make_external_id(FAKE_KEY, "id", "both"),
                                                         make_external_id(SECOND_KEY, "id", "both")])
        await save_song_values(song_id, {"file": PLACED_REF})

        work_id = await self.queue_and_run([song_id])

        self.assertIsNone(await self.find_work(work_id))
        self.assertEqual(second.offered, [])
        self.assertEqual(self.module.downloaded, [song_id])

    async def test_a_song_the_module_fails_stays_alone_in_the_payload_and_the_others_go_to_meta_once(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        self.module.modes["second"] = FAILS_QUIETLY

        work_id = await self.queue_and_run([self.song_id, second_id, third_id])

        song = await find_song(second_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        work = await self.find_work(work_id)
        self.assertEqual(work.payload, {"song_ids": [second_id]})
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, f"Songs [{second_id}] were not downloaded. song {second_id}: {FAILURE_TEXT}")
        self.assertEqual(await self.find_meta_packs(), [[self.song_id, third_id]])

    async def test_the_retry_downloads_only_the_songs_left_in_the_payload(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        self.module.modes["second"] = FAILS_QUIETLY
        work_id = await self.queue_and_run([self.song_id, second_id])
        self.module.modes.clear()

        await get_download_worker().run_work(work_id)

        self.assertEqual(self.module.offered, [[self.song_id, second_id], [second_id]])
        self.assertEqual(self.module.downloaded, [self.song_id, second_id])
        self.assertIsNone(await self.find_work(work_id))
        self.assertEqual(await self.find_meta_packs(), [[self.song_id], [second_id]])

    async def test_a_failure_wins_over_the_songs_that_wait_for_a_switched_off_module(self) -> None:
        await self.add_second_module(False)
        waiting_id = await self.create_placed_song("Waiting", SECOND_KEY, "waiting")
        self.module.modes["abc"] = FAILS_QUIETLY

        work_id = await self.queue_and_run([self.song_id, waiting_id])

        work = await self.find_work(work_id)
        self.assertEqual(work.payload, {"song_ids": [self.song_id, waiting_id]})
        self.assertEqual(work.attempts, 1)
        self.assertNotEqual(work.run_at, PARKED_RUN_AT)
        self.assertIn(f"Songs [{self.song_id}] were not downloaded", work.last_error)

    async def test_a_song_the_module_raises_for_leaves_the_old_file_and_its_status(self) -> None:
        self.module.modes["abc"] = RAISES

        work_id = await self.run_one_song()

        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        work = await self.find_work(work_id)
        self.assertEqual(work.last_error, FAILURE_TEXT)
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.payload, {"song_ids": [self.song_id]})
        self.assertEqual(await self.find_meta_packs(), [])

    async def test_a_permanent_failure_is_given_up_at_once(self) -> None:
        self.module.modes["abc"] = RAISES
        self.module.failure_class = PermanentError

        with self.assertLogs("ov_radio", level="ERROR"):
            work_id = await self.run_one_song()

        song = await find_song(self.song_id)
        self.assertEqual(song.file_status, FileStatus.ALTERED)
        self.assertEqual(song.module_comments, {FAKE_NAME: FAILURE_TEXT})
        self.assertIsNone(await self.find_work(work_id))

    async def test_a_work_whose_songs_no_longer_exist_fails_for_good(self) -> None:
        # An expired song is deleted for good, so its work has nothing to download
        await get_download_worker().queue_songs([self.song_id], None)
        async with session_factory() as session:
            await SongService(session).delete([self.song_id], trash=False)
        works = await self.find_works(WorkType.SONG_DOWNLOAD)

        with self.assertLogs("ov_radio", level="ERROR") as logs:
            await get_download_worker().run_work(works[0].id)

        self.assertIn(f"failed for good: Songs [{self.song_id}] do not exist", logs.output[0])
        self.assertEqual(await self.find_works(WorkType.SONG_DOWNLOAD), [])
        self.assertEqual(self.module.offered, [])

    async def test_a_song_in_the_trash_leaves_the_work_and_is_not_downloaded(self) -> None:
        trashed_id = await self.create_placed_song("Trashed", FAKE_KEY, "trashed")
        await save_song_values(trashed_id, {"deleted_at": datetime(2026, 1, 1)})
        trashed_status = await self.find_status(trashed_id)

        with self.assertLogs("ov_radio", level="WARNING") as logs:
            work_id = await self.queue_and_run([trashed_id, self.song_id])

        self.assertIn(f"[{trashed_id}]", logs.output[0])
        self.assertEqual(self.module.offered, [[self.song_id]])
        self.assertEqual(await self.find_status(trashed_id), trashed_status)
        self.assertIsNone(await self.find_work(work_id))

    # endregion

    # region Blocks

    async def test_a_blocked_module_is_not_called_and_the_songs_keep_their_status(self) -> None:
        get_module_registry().blocks.register_refusal(FAKE_NAME, None, 0, BLOCK_TEXT)
        status = await self.find_status(self.song_id)

        work_id = await self.run_one_song()

        song = await find_song(self.song_id)
        self.assertEqual(self.module.offered, [])
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, status)
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 0)
        self.assertEqual(work.last_error, BLOCK_TEXT)

    async def test_a_blocked_module_that_declares_no_key_of_the_songs_does_not_stop_them(self) -> None:
        # The block is looked at only for a module that declares an external key of one of the songs
        first = FakeSongModule(UNRELATED_KEY)
        loaded = self.add_module("fakeunrelated", first, priority=5)
        await get_module_registry().start_module(loaded)
        get_module_registry().blocks.register_refusal("fakeunrelated", None, 0, BLOCK_TEXT)

        work_id = await self.run_one_song()

        self.assertEqual(first.offered, [[self.song_id]])
        self.assertEqual(self.module.downloaded, [self.song_id])
        self.assertIsNone(await self.find_work(work_id))

    async def test_a_refusal_in_the_middle_keeps_the_done_songs_done_and_gives_the_rest_their_status(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        self.module.modes["second"] = REFUSES
        third_status = await self.find_status(third_id)

        work_id = await self.queue_and_run([self.song_id, second_id, third_id])

        work = await self.find_work(work_id)
        block = get_module_registry().blocks.find_block(FAKE_NAME, None)
        self.assertEqual(work.payload, {"song_ids": [second_id, third_id]})
        self.assertEqual(work.attempts, 0)
        self.assertEqual(work.last_error, BLOCK_TEXT)
        self.assertEqual(work.run_at, block.blocked_until)
        self.assertEqual(await self.find_status(self.song_id), FileStatus.PENDING)
        self.assertEqual(await self.find_status(second_id), FileStatus.ALTERED)
        self.assertEqual(await self.find_status(third_id), third_status)
        self.assertEqual(await self.find_meta_packs(), [[self.song_id]])

    async def test_the_retry_after_a_block_does_not_download_the_done_songs_again(self) -> None:
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        self.module.modes["second"] = REFUSES
        work_id = await self.queue_and_run([self.song_id, second_id, third_id])
        self.module.modes.clear()
        get_module_registry().blocks.remove_block(FAKE_NAME)

        await get_download_worker().run_work(work_id)

        self.assertEqual(self.module.offered, [[self.song_id, second_id, third_id], [second_id, third_id]])
        self.assertEqual(self.module.downloaded, [self.song_id, second_id, third_id])
        self.assertIsNone(await self.find_work(work_id))
        self.assertEqual(await self.find_meta_packs(), [[self.song_id], [second_id, third_id]])

    # endregion

    # region Cancel

    async def test_a_cancel_in_the_middle_keeps_the_done_songs_done_and_gives_the_rest_their_status(self) -> None:
        # The pause of the downloads cancels the running works; no song is left DOWNLOADING for the clean to fail it
        second_id = await self.create_placed_song("Second", FAKE_KEY, "second")
        third_id = await self.create_placed_song("Third", FAKE_KEY, "third")
        self.module.modes["second"] = HANGS
        third_status = await self.find_status(third_id)
        task = asyncio.create_task(self.queue_and_run([self.song_id, second_id, third_id]))
        await asyncio.wait_for(self.module.started.wait(), 10)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        second = await find_song(second_id)
        self.assertEqual(second.file, PLACED_REF)
        self.assertEqual(second.file_status, FileStatus.ALTERED)
        self.assertEqual(await self.find_status(self.song_id), FileStatus.PENDING)
        self.assertEqual(await self.find_status(third_id), third_status)
        self.assertEqual(await self.find_work_payloads(), [[second_id, third_id]])
        self.assertEqual(await self.find_meta_packs(), [[self.song_id]])
        self.assertEqual(await get_download_worker().fail_downloading_songs("Download interrupted"), 0)

    async def test_a_placed_song_waiting_in_the_pack_keeps_its_status_until_its_download_starts(self) -> None:
        waiting_id = await self.create_placed_song("Waiting", FAKE_KEY, "waiting")
        self.module.modes["abc"] = HANGS
        waiting_status = await self.find_status(waiting_id)
        task = asyncio.create_task(self.queue_and_run([self.song_id, waiting_id]))
        await asyncio.wait_for(self.module.started.wait(), 10)

        self.assertEqual(await self.find_status(self.song_id), FileStatus.DOWNLOADING)
        self.assertEqual(await self.find_status(waiting_id), waiting_status)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertEqual(await self.find_status(self.song_id), FileStatus.ALTERED)
        self.assertEqual(await self.find_status(waiting_id), waiting_status)

    async def test_a_song_deleted_while_the_pack_runs_is_no_error(self) -> None:
        self.module.modes["abc"] = HANGS
        task = asyncio.create_task(self.run_one_song())
        await asyncio.wait_for(self.module.started.wait(), 10)
        async with session_factory() as session:
            await SongService(session).delete([self.song_id], trash=False)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    # endregion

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
