import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.payloads.download_payload import DownloadPayload
from ov_radio.modules.pipelines.results.download_result import DownloadResult
from ov_radio.modules.songs.imported_song import ImportedSong
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

logger = logging.getLogger(__name__)


class DownloadFlow:
    # Downloads a source to the database: the modules with its type are asked by priority until one brings all its songs.
    # The songs downloaded are kept in the payload of the work as they come, so the next module and an attempt after a
    # failure, which find them known, still give them back. payload: DownloadPayload

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path,
                 pack_size: int) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root
        self.pack_size = pack_size

    async def download_source(self, work: Work) -> DownloadResult:
        # The cache dir of the flow goes away whatever happens
        payload = DownloadPayload.from_payload(work.payload)
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            async with self.session_factory() as session:
                try:
                    return await self.offer_source_to_modules(session, work, payload, cache_dir)
                except Exception:
                    await session.rollback()
                    raise
        finally:
            shutil.rmtree(cache_dir)

    async def offer_source_to_modules(self, session: AsyncSession, work: Work, payload: DownloadPayload,
                                      cache_dir: Path) -> DownloadResult:
        # A module that does not take the source, fails or is refused by its service leaves it to the next one; so does
        # one that leaves songs FAILED, for the next one to download them, and what it brought is the result whatever
        # happens after. Nobody brought anything: the work gets the error of the modules that could, to wait or to try
        # again, else why each one does not take the source
        source = payload.source
        brought = None
        failed_ids: set[int] = set()
        errors = []
        for module in self.registry.list_source_modules(source["type"]):
            if not self.registry.is_module_running(module.name):
                if self.registry.is_ref_taken(module, source["type"], source["ref"]):
                    errors.append(ModuleOffError(f"Module {module.name} is switched off"))
                continue
            try:
                result = await self.download_with_module(session, module, work, payload, cache_dir, failed_ids)
            except ModuleBlockedError as error:
                # The block has its own log. A module blocked before was not asked: it counts only for a source it takes
                await session.rollback()
                if self.registry.is_ref_taken(module, source["type"], source["ref"]):
                    errors.append(error)
                result = None if brought is None else payload.result
            except Exception as error:
                await session.rollback()
                logger.warning(f"Work {work.id}: module {module.name} failed with the source: {error!r}")
                errors.append(error)
                result = None if brought is None else payload.result
            if result is None:
                continue
            brought = self.join_results(brought, result)
            if not failed_ids:
                return brought
            await self.save_partial_result(work, payload, brought)

        if brought is not None:
            return brought
        if errors:
            raise self.registry.choose_stop_error(errors)
        if self.registry.list_source_modules(source["type"]):
            self.registry.check_source_ref(source["type"], source["ref"])
        raise LookupError(f"No module downloads sources of type {source['type']}")

    def join_results(self, brought: DownloadResult | None, result: DownloadResult) -> DownloadResult:
        # The songs the modules before brought, in their order, then the ones only the last one has. The downloaded ones
        # of the last result have the ones before already
        if brought is None:
            return result
        brought_ids = set()
        for song in brought.songs:
            brought_ids.add(song.song_id)
        songs = list(brought.songs)
        for song in result.songs:
            if song.song_id not in brought_ids:
                songs.append(song)
        return DownloadResult(songs=songs, downloaded_ids=result.downloaded_ids)

    async def download_with_module(self, session: AsyncSession, module: Module, work: Work, payload: DownloadPayload,
                                   cache_dir: Path, failed_ids: set[int]) -> DownloadResult | None:
        # None when the module does not take the source. The account of the call is the one of the user of the work, else
        # the server's. An account whose service refuses everything is blocked: a source is not offered to it while the
        # block lasts, and its next one after that is the probe. The refusal of a call blocks that account only. Each
        # module has its own cache dir, so none finds the files another one left halfway
        module_cache_dir = cache_dir / module.name
        module_cache_dir.mkdir(exist_ok=True)
        context = await ModuleContextBuilder(session).build_context(module, CallPurpose.DOWNLOAD,
                                                                   payload.account_user_id, module_cache_dir)
        # No transaction stays open while the service of the module answers
        await session.commit()
        account_id = module.find_download_account_id(context)
        blocks = self.registry.blocks
        with blocks.guard_module_call(module.name, account_id, work.id) as is_probe:
            songs = await module.download_source(payload.source, payload.origin, context, payload.hint)
            if songs is False:
                return None
            result = await self.consume_songs(session, module, account_id, work, payload, songs, failed_ids)
            if is_probe:
                blocks.end_probe_well(module.name, account_id, work.id)
        return result

    async def consume_songs(self, session: AsyncSession, module: Module, account_id: int | None, work: Work,
                            payload: DownloadPayload, songs: AsyncIterator[tuple[Song, bool]],
                            failed_ids: set[int]) -> DownloadResult:
        # Every song in the order of the source, with its first external id, read a pack at a time as they come: meta
        # may merge a song at any moment, and whoever writes the songs finds it by that id. The ones downloaded now join
        # the ones of earlier modules and attempts, and are kept in the payload in packs as they fill and when the loop
        # breaks. failed_ids has the songs no module could download so far
        downloaded_ids = []
        if payload.result is not None:
            downloaded_ids = list(payload.result.downloaded_ids)
        result = DownloadResult(songs=[], downloaded_ids=downloaded_ids)
        unread_ids = []
        unsaved_count = 0
        try:
            async for song, is_downloaded in songs:
                if song.id is None:
                    raise ValueError(f"Module {module.name} yielded a song it did not save")
                unread_ids.append(song.id)
                if song.file_status == FileStatus.FAILED:
                    failed_ids.add(song.id)
                else:
                    failed_ids.discard(song.id)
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
                    await self.save_partial_result(work, payload, result)
                    unsaved_count = 0
        except (Exception, asyncio.CancelledError):
            await session.rollback()
            await self.add_imported_songs(result, unread_ids)
            await self.save_partial_result(work, payload, result)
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

    async def save_partial_result(self, work: Work, payload: DownloadPayload, result: DownloadResult) -> None:
        payload.result = result
        item = {
            "id": work.id,
            "payload": payload.to_payload(),
        }
        async with self.session_factory() as session:
            await WorkService(session).save([item])
