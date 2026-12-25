import logging
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry

logger = logging.getLogger(__name__)


class MetaFlow:
    # Database to meta to database: each module decides itself whether it does anything and sets the info_status itself

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def process_song_ids(self, song_ids: list[int], module_names: list[str]) -> list[dict[str, Any]]:
        # Every module gets every song, also the ones that failed before it. The songs that fail in a module, and did not
        # fail in an earlier one, go back as a retry for that module and the ones after it
        modules = self.list_modules_to_run(module_names)
        retries = []
        failed_song_ids = set()
        for position, module in enumerate(modules):
            error_by_song_id = await self.process_pack(module, song_ids)
            retry_song_ids = []
            for song_id in song_ids:
                if song_id not in error_by_song_id:
                    continue
                if song_id in failed_song_ids:
                    continue
                retry_song_ids.append(song_id)
            failed_song_ids.update(error_by_song_id.keys())

            if retry_song_ids:
                retry_module_names = []
                for later_module in modules[position:]:
                    retry_module_names.append(later_module.name)
                retry = {
                    "song_ids": retry_song_ids,
                    "modules": retry_module_names,
                    "last_error": error_by_song_id[retry_song_ids[0]],
                }
                retries.append(retry)
        return retries

    def list_modules_to_run(self, module_names: list[str]) -> list[Module]:
        # Empty names: every running meta module, in the order of the registry
        modules = []
        for module in self.registry.get_running_modules_with(ModuleCapability.ADD_META):
            if not module_names or module.name in module_names:
                modules.append(module)
        return modules

    async def process_pack(self, module: Module, song_ids: list[int]) -> dict[int, str]:
        # The songs that failed, by id, with the error; an exception fails every song of the pack
        async with self.session_factory() as session:
            context = await ModuleContextBuilder(session).build_context(module, CallPurpose.META, None, None)
            try:
                error_by_song_id = await module.process_songs(song_ids, context)
                if error_by_song_id:
                    logger.warning(f"Meta module {module.name} failed with {len(error_by_song_id)} songs")
                return error_by_song_id
            except Exception as error:
                logger.exception(f"Meta module {module.name} failed")
                error_text = str(error)
                if not error_text:
                    error_text = type(error).__name__
                error_by_song_id = {}
                for song_id in song_ids:
                    error_by_song_id[song_id] = error_text
                return error_by_song_id
