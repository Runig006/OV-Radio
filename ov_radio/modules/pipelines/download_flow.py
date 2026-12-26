import asyncio
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.song import Song
from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.results.download_result import DownloadResult
from ov_radio.modules.songs.imported_song import ImportedSong
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService


class DownloadFlow:
    # Downloads a source to the database: the first module, by priority, that takes it owns it. The songs downloaded are
    # kept in the payload of the work as they come, so an attempt after a failure, which finds them known, still gives
    # them back. payload: source {type, ref, options}, origin, hint (what the core believes the song of the source is,
    # None when the user gave the source) and account_user_id, whose accounts the module uses before the server's

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path,
                 pack_size: int) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root
        self.pack_size = pack_size

    async def download_source(self, work: Work) -> DownloadResult:
        # The cache dir of the flow goes away whatever happens
        hint = None
        if work.payload.get("hint") is not None:
            hint = SongHint.from_payload(work.payload["hint"])
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            async with self.session_factory() as session:
                try:
                    return await self.offer_source_to_modules(session, work, hint, cache_dir)
                except Exception:
                    await session.rollback()
                    raise
        finally:
            shutil.rmtree(cache_dir)

    async def offer_source_to_modules(self, session: AsyncSession, work: Work, hint: SongHint | None,
                                      cache_dir: Path) -> DownloadResult:
        # A module that is not running (switched off or failed to start) is not asked; when the type of the source is one
        # of its own and nobody else takes it, the work waits for it
        source = work.payload["source"]
        off_name = None
        for module in self.registry.get_modules_with(ModuleCapability.DOWNLOAD_SOURCE):
            if not self.registry.is_module_running(module.name):
                if off_name is None and source["type"] in module.SOURCE_TYPES:
                    off_name = module.name
                continue
            result = await self.download_with_module(session, module, work, hint, cache_dir)
            if result is not None:
                return result

        if off_name is not None:
            raise ModuleOffError(f"Module {off_name} is switched off")
        raise LookupError(f"No module downloads sources of type {source['type']}")

    async def download_with_module(self, session: AsyncSession, module: Module, work: Work, hint: SongHint | None,
                                   cache_dir: Path) -> DownloadResult | None:
        # None when the source is not the module's. The account of the call is the one of the user of the work, else the
        # server's. An account whose service refuses everything is blocked: a source of the types of its module is not
        # offered to it while the block lasts, and its next one after that is the probe. The refusal of a call blocks
        # that account only, and the work gets the error to wait for the block to end
        source = work.payload["source"]
        context = await ModuleContextBuilder(session).build_context(module, CallPurpose.DOWNLOAD,
                                                                   work.payload["account_user_id"], cache_dir)
        # No transaction stays open while the service of the module answers
        await session.commit()
        account_id = module.find_download_account_id(context)
        blocks = self.registry.blocks
        is_guarded = source["type"] in module.SOURCE_TYPES
        with blocks.guard_module_call(module.name, account_id, work.id, is_guarded) as is_probe:
            songs = await module.download_source(source, work.payload["origin"], context, hint)
            if songs is False:
                return None
            result = await self.consume_songs(session, module, account_id, work, songs)
            if is_probe:
                blocks.end_probe_well(module.name, account_id, work.id)
        return result

    async def consume_songs(self, session: AsyncSession, module: Module, account_id: int | None, work: Work,
                            songs: AsyncIterator[tuple[Song, bool]]) -> DownloadResult:
        # Every song in the order of the source, with its first external id, read a pack at a time as they come: meta
        # may merge a song at any moment, and whoever writes the songs finds it by that id. The ones downloaded now join
        # the ones of earlier attempts, and are kept in the payload in packs as they fill and when the loop breaks
        downloaded_ids = []
        if work.payload.get("result") is not None:
            downloaded_ids = DownloadResult.from_payload(work.payload["result"]).downloaded_ids
        result = DownloadResult(songs=[], downloaded_ids=downloaded_ids)
        unread_ids = []
        unsaved_count = 0
        try:
            async for song, is_downloaded in songs:
                if song.id is None:
                    raise ValueError(f"Module {module.name} yielded a song it did not save")
                unread_ids.append(song.id)
                if len(unread_ids) >= self.pack_size:
                    await self.add_imported_songs(result, unread_ids)
                    unread_ids = []
                if not is_downloaded or song.id in result.downloaded_ids:
                    continue
                result.downloaded_ids.append(song.id)
                unsaved_count += 1
                # The first song downloaded proves the service answers: a long source does not hold the other works
                self.registry.blocks.end_probe_well(module.name, account_id, work.id)
                if unsaved_count >= self.pack_size:
                    await self.add_imported_songs(result, unread_ids)
                    unread_ids = []
                    await self.save_partial_result(work, result)
                    unsaved_count = 0
        except (Exception, asyncio.CancelledError):
            await session.rollback()
            await self.add_imported_songs(result, unread_ids)
            await self.save_partial_result(work, result)
            raise
        await self.add_imported_songs(result, unread_ids)
        return result

    async def add_imported_songs(self, result: DownloadResult, song_ids: list[int]) -> None:
        # The songs go into the result with their first external id, in one read of their own session; a song gone
        # meanwhile has none, and is known by its id only
        external_id_by_song_id = {}
        async with self.session_factory() as session:
            for song in await SongService(session).find_by_ids(song_ids):
                if song.external_ids:
                    external_id = {
                        "provider": song.external_ids[0].provider,
                        "key_type": song.external_ids[0].key_type,
                        "external_id": song.external_ids[0].external_id,
                    }
                    external_id_by_song_id[song.id] = external_id
        for song_id in song_ids:
            result.songs.append(ImportedSong(song_id=song_id, external_id=external_id_by_song_id.get(song_id)))

    async def save_partial_result(self, work: Work, result: DownloadResult) -> None:
        payload: dict[str, Any] = dict(work.payload)
        payload["result"] = result.to_payload()
        item = {
            "id": work.id,
            "payload": payload,
        }
        async with self.session_factory() as session:
            await WorkService(session).save([item])
