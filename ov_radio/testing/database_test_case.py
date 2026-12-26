from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from typing import Any

import ov_radio.models  # noqa: F401
from ov_radio.database.base import Base, utc_now
from ov_radio.database.sessions import engine, session_factory
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_blocks import ModuleBlocks
from ov_radio.modules.module_registry import DEFAULT_PRIORITY, get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker

FAKE_VERSION = "1"

# Works run_due_works runs at most: more means a work that never ends
MAX_RUN_WORKS = 200


class DatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    # A test with the tables made again from the models and the registry of modules empty: each test adds the modules
    # it uses, and they are gone after it

    async def asyncSetUp(self) -> None:
        registry = get_module_registry()
        registry.modules_by_name.clear()
        registry.blocks = ModuleBlocks()
        self.addCleanup(registry.modules_by_name.clear)

        # The app makes every worker when it starts; a work that wakes the worker of its children needs it made
        get_download_worker()
        get_meta_worker()
        get_discover_worker()
        get_suggest_worker()
        get_find_worker()
        await self.reset_database()

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    async def reset_database(self) -> None:
        # Every test gets its own connections: the loop of the last one is gone
        await engine.dispose()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)

    def add_module(self, name: str, instance: Module, priority: int = DEFAULT_PRIORITY) -> LoadedModule:
        # A module of the test, loaded and switched on but not started: a test starts it when it needs it running
        instance.name = name
        instance.version = FAKE_VERSION
        loaded = LoadedModule(name, FAKE_VERSION, priority, "loaded", None, instance)
        get_module_registry().modules_by_name[name] = loaded
        return loaded

    async def register_settings(self) -> None:
        # The settings the app registers when it starts: the ones of the workers and of the modules in the registry
        async with session_factory() as session:
            setting_service = SettingService(session)
            await get_download_worker().register_download_settings(setting_service)
            await get_meta_worker().register_meta_settings(setting_service)
            await get_discover_worker().register_discover_settings(setting_service)
            await get_suggest_worker().register_suggest_settings(setting_service)
            await get_find_worker().register_find_settings(setting_service)
            await get_module_registry().register_modules_settings(setting_service)

    async def run_due_works(self, types: list[int] | None = None) -> list[int]:
        # Every work due now, of the types or of every worker, children and parents, each by the worker of its type, one
        # after another until none is due: what the workers of the app would run. Answers the ids it ran, in order
        run_ids = []
        while len(run_ids) < MAX_RUN_WORKS:
            run_types = types
            if run_types is None:
                run_types = list(BasicPipelineWorker.workers_by_type)
            async with session_factory() as session:
                work = await WorkService(session).find_next_due_work(run_types, utc_now(), [])
            if work is None:
                return run_ids
            await BasicPipelineWorker.workers_by_type[work.type].run_work(work.id)
            run_ids.append(work.id)
        raise AssertionError(f"Works still due after {MAX_RUN_WORKS} runs: {run_ids[-10:]}")

    async def save_setting(self, key: str, value: Any) -> None:
        async with session_factory() as session:
            setting_service = SettingService(session)
            item = {
                "id": await setting_service.find_id_by_key(key),
                "value": value,
            }
            await setting_service.save([item])
