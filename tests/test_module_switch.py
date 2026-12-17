import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

# The settings are read once, on the first import of the app: they point at a folder of this run
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)
os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_SECRET_KEY"] = "test"

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.module_controller import ModuleController
from ov_radio.database import engine, session_factory
from ov_radio.models.base import Base, utc_now
from ov_radio.models.module_state import ModuleState
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

FAKE_NAME = "fakeswitch"
FAKE_TYPE = "fake-switch.example"


class FakeSwitchModule(Module):
    SOURCE_TYPES = (FAKE_TYPE,)

    def __init__(self) -> None:
        self.events = []

    async def start_module(self) -> None:
        self.events.append("start")

    async def stop_module(self) -> None:
        self.events.append("stop")

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        self.events.append("download")
        return True

    async def process_songs(self, song_ids: list[int], session: AsyncSession, settings: dict[str, Any]) -> dict[int, str]:
        self.events.append("meta")
        return {}


class TestModuleSwitch(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        await engine.dispose()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        self.module = FakeSwitchModule()
        self.module.name = FAKE_NAME
        self.module.version = "1"
        self.loaded = LoadedModule(FAKE_NAME, "1", 100, "loaded", None, self.module)
        registry = get_module_registry()
        registry.modules_by_name[FAKE_NAME] = self.loaded
        self.addCleanup(registry.modules_by_name.pop, FAKE_NAME)
        async with session_factory() as session:
            setting_service = SettingService(session)
            await get_download_worker().register_download_settings(setting_service)
            await get_meta_worker().register_meta_settings(setting_service)
            await registry.register_modules_settings(setting_service)

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def switch(self, is_enabled: bool) -> dict[str, Any]:
        async with session_factory() as session:
            return await ModuleController().switch_module(FAKE_NAME, is_enabled, session)

    async def save_download_work(self) -> int:
        item = {
            "type": WorkType.DOWNLOAD,
            "payload": {"type": FAKE_TYPE, "ref": {}},
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def save_song(self) -> int:
        item = {
            "title": "Switched",
            "file_status": FileStatus.PLACED,
            "info_status": InfoStatus.PENDING,
            "origin": SongOrigin.UPLOAD,
        }
        async with session_factory() as session:
            songs = await SongService(session).save([item])
        return songs[0].id

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            return await session.get(Work, work_id)

    async def test_switch_is_not_a_setting(self) -> None:
        async with session_factory() as session:
            self.assertNotIn("enabled", await SettingService(session).get_values_by_prefix(FAKE_NAME + "."))

    async def test_a_module_never_switched_is_on(self) -> None:
        async with session_factory() as session:
            await get_module_registry().start_modules(ModuleStateService(session))
        self.assertTrue(self.loaded.is_enabled)
        self.assertEqual(self.module.events, ["start"])
        await get_module_registry().stop_modules()

    async def test_only_modules_switched_on_start(self) -> None:
        answer = await self.switch(False)
        self.assertEqual(answer["state"], "off")
        self.assertFalse(answer["is_enabled"])
        self.loaded.is_enabled = True
        self.module.events.clear()
        async with session_factory() as session:
            await get_module_registry().start_modules(ModuleStateService(session))
        self.assertEqual(self.module.events, [])
        self.assertFalse(self.loaded.is_running)
        self.assertFalse(self.loaded.is_enabled)
        async with session_factory() as session:
            states = (await session.scalars(select(ModuleState))).all()
        self.assertEqual(len(states), 1)

    async def test_switch_starts_and_stops_the_module(self) -> None:
        await self.switch(True)
        await self.switch(True)
        self.assertTrue(self.loaded.is_running)
        await self.switch(False)
        await self.switch(False)
        self.assertFalse(self.loaded.is_running)
        self.assertEqual(self.module.events, ["start", "stop"])

    async def test_work_of_a_module_off_waits_without_spending_attempts(self) -> None:
        await self.switch(False)
        work_id = await self.save_download_work()
        await get_download_worker().run_work(work_id)
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 0)
        self.assertEqual(work.run_at, PARKED_RUN_AT)
        self.assertEqual(work.last_error, f"Module {FAKE_NAME} is switched off")
        self.assertNotIn("download", self.module.events)
        async with session_factory() as session:
            self.assertIsNone(await WorkService(session).find_next_run_at([WorkType.DOWNLOAD], [], []))

        await self.switch(True)
        work = await self.find_work(work_id)
        self.assertLessEqual(work.run_at, utc_now())
        await get_download_worker().run_work(work_id)
        self.assertIn("download", self.module.events)
        self.assertIsNone(await self.find_work(work_id))

    async def queue_meta(self, song_id: int) -> None:
        await get_meta_worker().queue_songs([song_id], [])

    async def run_only_meta_work(self) -> None:
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.META], [], 10)
        await get_meta_worker().run_work(works[0].id)

    async def test_meta_skips_a_module_off(self) -> None:
        song_id = await self.save_song()
        await self.switch(False)
        await self.queue_meta(song_id)
        await self.run_only_meta_work()
        self.assertNotIn("meta", self.module.events)

        await self.switch(True)
        await self.queue_meta(song_id)
        await self.run_only_meta_work()
        self.assertIn("meta", self.module.events)


if __name__ == "__main__":
    unittest.main()
