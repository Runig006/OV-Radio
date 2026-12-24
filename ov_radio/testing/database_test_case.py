from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from typing import Any

import ov_radio.models  # noqa: F401
from ov_radio.database import engine, session_factory
from ov_radio.models.base import Base
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_blocks import ModuleBlocks
from ov_radio.modules.module_registry import DEFAULT_PRIORITY, get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker

FAKE_VERSION = "1"


class DatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    # A test with the tables made again from the models and the registry of modules empty: each test adds the modules
    # it uses, and they are gone after it

    async def asyncSetUp(self) -> None:
        registry = get_module_registry()
        registry.modules_by_name.clear()
        registry.blocks = ModuleBlocks()
        self.addCleanup(registry.modules_by_name.clear)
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
            await get_suggest_worker().register_suggest_settings(setting_service)
            await get_find_worker().register_find_settings(setting_service)
            await get_module_registry().register_modules_settings(setting_service)

    async def save_setting(self, key: str, value: Any) -> None:
        async with session_factory() as session:
            setting_service = SettingService(session)
            item = {
                "id": await setting_service.find_id_by_key(key),
                "value": value,
            }
            await setting_service.save([item])
