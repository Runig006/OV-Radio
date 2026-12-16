import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService

logger = logging.getLogger(__name__)


class MetaFlow:
    # Database to meta to database: each module decides itself whether it does anything and sets the info_status itself

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def process_song_ids(self, song_ids: list[int]) -> None:
        # Each module gets the songs as the one before left them, in a session of its own: what a failed module did not
        # save goes with its session, it is logged and the next one goes on. A failure fails the work after the last
        # module, so the pack comes back to every module until meta.max_attempts
        failed_names = []
        for module in self.registry.list_meta_modules():
            async with self.session_factory() as session:
                settings = await SettingService(session).get_values_by_prefix(module.name + ".")
                songs = await SongService(session).find_by_ids(song_ids)
                try:
                    await module.process_songs(songs, session, settings)
                except Exception:
                    logger.exception(f"Meta module {module.name} failed")
                    failed_names.append(module.name)

        if failed_names:
            raise RuntimeError(f"Meta modules failed: {', '.join(failed_names)}")
