import logging
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.payloads.meta_payload import MetaPayload
from ov_radio.modules.pipelines.results.meta_result import MetaResult
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.song_service import SongService

logger = logging.getLogger(__name__)


class MetaFlow:
    # Database to meta to database: the running meta modules, or the ones the work names, one after another, each one
    # after the modules that declare the external ids it requires. Each module decides itself whether it does anything
    # and sets the info_status itself; one that requires ids only gets the songs that have them by then. A song merged
    # into another goes on as the one that stays. The songs that fail go back to the modules they failed in and to the
    # ones that require the ids of those. payload: MetaPayload

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def process_songs(self, work: Work) -> MetaResult:
        failed = {}
        merged = {}
        payload = MetaPayload.from_payload(work.payload)
        song_ids = payload.song_ids
        for module in self.list_modules_to_run(payload.modules):
            module_song_ids = await self.find_songs_with_required_ids(module, song_ids)
            if not module_song_ids:
                continue
            processed = await self.process_pack(module, module_song_ids)
            if processed.failed:
                failed[module.name] = processed.failed
            merged.update(processed.merged)
            song_ids = self.replace_merged_ids(song_ids, merged)
        return MetaResult(failed=self.replace_failed_ids(failed, merged))

    def list_modules_to_run(self, module_names: list[str]) -> list[Module]:
        modules = []
        for module in self.registry.get_running_meta_modules():
            if not module_names or module.name in module_names:
                modules.append(module)
        return modules

    async def find_songs_with_required_ids(self, module: Module, song_ids: list[int]) -> list[int]:
        # Every song for a module that requires no ids; else the ones with an external id of each provider it requires,
        # in one read
        if not module.REQUIRES:
            return song_ids
        async with self.session_factory() as session:
            songs = await SongService(session).find_by_ids(song_ids)
        ready_ids = set()
        for song in songs:
            if self.has_required_ids(module, song.external_ids):
                ready_ids.add(song.id)
        module_song_ids = []
        for song_id in song_ids:
            if song_id in ready_ids:
                module_song_ids.append(song_id)
        return module_song_ids

    def has_required_ids(self, module: Module, external_ids: list) -> bool:
        providers = set()
        for external_id in external_ids:
            providers.add(external_id.provider)
        for provider in module.REQUIRES:
            if provider not in providers:
                return False
        return True

    async def process_pack(self, module: Module, song_ids: list[int]) -> ProcessedSongs:
        # An exception fails every song of the pack
        async with self.session_factory() as session:
            context = await ModuleContextBuilder(session).build_context(module, CallPurpose.META, None, None)
            try:
                processed = await module.process_songs(song_ids, context)
            except Exception as error:
                logger.exception(f"Meta module {module.name} failed")
                error_text = str(error)
                if not error_text:
                    error_text = type(error).__name__
                failed = {}
                for song_id in song_ids:
                    failed[song_id] = error_text
                return ProcessedSongs(failed=failed, merged={})
            if processed.failed:
                logger.warning(f"Meta module {module.name} failed with {len(processed.failed)} songs")
            return processed

    def replace_merged_ids(self, song_ids: list[int], merged: dict[int, int]) -> list[int]:
        # Each id as the song it is now, each song once, in the order given
        kept_ids = []
        for song_id in song_ids:
            kept_id = self.find_kept_id(song_id, merged)
            if kept_id not in kept_ids:
                kept_ids.append(kept_id)
        return kept_ids

    def find_kept_id(self, song_id: int, merged: dict[int, int]) -> int:
        # The song a song is now: the one it was merged into, through every merge after that one
        kept_id = song_id
        while kept_id in merged:
            kept_id = merged[kept_id]
        return kept_id

    def replace_failed_ids(self, failed: dict[str, dict[int, str]],
                           merged: dict[int, int]) -> dict[str, dict[int, str]]:
        # A song that failed in a module and was merged by a later one failed as the one it went into
        kept_failed = {}
        for module_name, errors in failed.items():
            kept_failed[module_name] = {}
            for song_id, error in errors.items():
                kept_failed[module_name][self.find_kept_id(song_id, merged)] = error
        return kept_failed

    # region Retries

    def list_retries(self, module_names: list[str], failed: dict[str, dict[int, str]]) -> list[dict[str, Any]]:
        # The songs that failed go back to the modules of the work they failed in, and to the ones that require ids of
        # those, which could not run on them: one retry {song_ids, modules, last_error} per set of modules, its songs in
        # the order they failed and the error of the first one. A module switched off meanwhile gets nothing back
        modules = self.list_modules_to_run(module_names)
        error_by_song_id = {}
        for module in modules:
            if module.name not in failed:
                continue
            for song_id, error in failed[module.name].items():
                if song_id not in error_by_song_id:
                    error_by_song_id[song_id] = error
        song_ids_by_names = {}
        for song_id in error_by_song_id:
            names = self.list_retry_names(song_id, modules, failed)
            song_ids_by_names.setdefault(names, []).append(song_id)
        retries = []
        for names, song_ids in song_ids_by_names.items():
            retry = {
                "song_ids": song_ids,
                "modules": list(names),
                "last_error": error_by_song_id[song_ids[0]],
            }
            retries.append(retry)
        return retries

    def list_retry_names(self, song_id: int, modules: list[Module],
                         failed: dict[str, dict[int, str]]) -> tuple[str, ...]:
        # In the order they run: the modules the song failed in, and the ones that require ids of one already in
        retry_modules = []
        for module in modules:
            if song_id in failed.get(module.name, {}) or self.requires_ids_of(module, retry_modules):
                retry_modules.append(module)
        return tuple(module.name for module in retry_modules)

    def requires_ids_of(self, module: Module, owners: list[Module]) -> bool:
        # Whether the module requires a provider one of the owners declares
        for provider in module.REQUIRES:
            for owner in owners:
                if provider in owner.EXTERNAL_KEYS:
                    return True
        return False

    # endregion
