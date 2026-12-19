import ov_radio.testing.test_environment  # noqa: F401

from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.song_controller import SongController
from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

FAKE_NAME = "fakesong"
FAKE_KEY = "fakesong.test"
OTHER_KEY = "other.test"
FAKE_ID = "abc"
PLACED_REF = "local://Artist/Song.opus"
STAGED_REF = "temp://new.opus"


class FakeSongModule(Module):
    # Downloads a song again from its key: the new file is a staged ref, or nothing when it is told to fail
    EXTERNAL_KEYS = {
        FAKE_KEY: {
            "patterns": ["^(?P<id>[a-z]+)$"],
            "url": "https://fake.test/{id}",
            "icon": "fa-solid fa-music",
        },
    }

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, str]] = []
        self.fails = False

    async def download_song(self, song: Song, provider: str, external_id: str, session: AsyncSession, cache_dir: Path,
                            settings: dict[str, Any]) -> Song:
        self.calls.append((song.id, provider, external_id))
        item = {
            "id": song.id,
            "file_status": FileStatus.FAILED,
        }
        if not self.fails:
            item["file"] = STAGED_REF
            item["file_status"] = FileStatus.PENDING
        songs = await SongService(session).save([item])
        return songs[0]


class TestRedownload(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeSongModule()
        self.loaded = self.add_module(FAKE_NAME, self.module)
        await get_module_registry().start_module(self.loaded)
        await self.register_settings()
        external_ids = [make_external_id(OTHER_KEY, "other"), make_external_id(FAKE_KEY, FAKE_ID)]
        self.song_id = await create_song("Song", external_ids=external_ids)
        await save_song_values(self.song_id, {"file": PLACED_REF})

    # region Helpers

    async def list_downloads(self) -> list[dict[str, str]]:
        async with session_factory() as session:
            return await SongController().list_song_downloads(id=self.song_id, session=session)

    async def queue_redownload(self, module: str) -> dict[str, Any]:
        async with session_factory() as session:
            return await SongController().queue_redownload(id=self.song_id, module=module, session=session)

    async def find_works(self, work_type: WorkType) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([work_type], [], 50)

    async def run_redownload(self) -> None:
        await self.queue_redownload(FAKE_NAME)
        works = await self.find_works(WorkType.REDOWNLOAD)
        await get_download_worker().run_work(works[0].id)

    # endregion

    async def test_the_running_module_with_a_key_of_the_song_is_offered(self) -> None:
        downloads = await self.list_downloads()

        expected = {
            "module": FAKE_NAME,
            "provider": FAKE_KEY,
            "external_id": FAKE_ID,
        }
        self.assertEqual(downloads, [expected])

    async def test_a_switched_off_module_is_not_offered(self) -> None:
        await get_module_registry().stop_module(self.loaded)

        self.assertEqual(await self.list_downloads(), [])
        with self.assertRaises(LookupError):
            await self.queue_redownload(FAKE_NAME)

    async def test_the_same_redownload_is_queued_once(self) -> None:
        first = await self.queue_redownload(FAKE_NAME)
        second = await self.queue_redownload(FAKE_NAME)

        self.assertEqual(first, {"queued": True})
        self.assertEqual(second, {"queued": False})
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

    async def test_a_failed_download_leaves_the_old_file_and_its_status(self) -> None:
        self.module.fails = True

        await self.run_redownload()

        song = await find_song(self.song_id)
        self.assertEqual(song.file, PLACED_REF)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        works = await self.find_works(WorkType.REDOWNLOAD)
        self.assertEqual(works[0].last_error, f"Module {FAKE_NAME} could not download song {self.song_id} again")
        self.assertEqual(await self.find_works(WorkType.META), [])
