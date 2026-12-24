import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_call_builder import ModuleCallBuilder
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

logger = logging.getLogger(__name__)

# The statuses a module leaves a song in when it did not download it: still asked for, cut short, or failed
NOT_DOWNLOADED_STATUSES = (FileStatus.REQUESTED, FileStatus.DOWNLOADING, FileStatus.FAILED)

# How many failed songs the error of the work tells the reason of
FAILED_ERRORS_SHOWN = 3


class SongDownloadFlow:
    # Downloads the songs of a work, a pack of them: the modules are asked in the order of the registry with the songs
    # nobody took yet, and each takes the ones it can download. A song that is downloaded, or needs no download, leaves
    # the payload of the work at once, so a pause, a block or a retry never downloads it twice. The pack is not set
    # REQUESTED: a placed song stays playable until its own download starts. However the flow ends, the songs still not
    # downloaded get back the status they had. A song that failed stays in the payload, and the work fails with why at
    # the end, after the other songs were done

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path,
                 pack_size: int) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root
        self.pack_size = pack_size

        # The songs of the work as they were read when it started, and the status each had
        self.songs_by_id: dict[int, Song] = {}
        self.status_by_id: dict[int, int] = {}

        # The payload: the songs not downloaded yet. The untaken are the ones no module took so far
        self.remaining_ids: list[int] = []
        self.untaken_ids: list[int] = []

        # The songs a module took and failed, with the name of that module; the modules that are switched off and the first
        # one that waits for songs nobody took
        self.failed_module_by_id: dict[int, str] = {}
        self.off_modules: list[Module] = []
        self.off_name: str | None = None

    async def download_songs(self, work: Work) -> None:
        # The cache dir of the flow goes away whatever happens
        await self.load_songs(work)
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            try:
                await self.offer_songs_to_modules(work, cache_dir)
            except BaseException:
                await self.restore_file_statuses()
                raise
            await self.settle_untaken_songs(work)
            await self.restore_file_statuses()
            await self.raise_leftovers()
        finally:
            shutil.rmtree(cache_dir)

    async def load_songs(self, work: Work) -> None:
        # The songs that do not exist or are in the trash leave the work
        song_ids = work.payload["song_ids"]
        async with self.session_factory() as session:
            songs = await SongService(session).find_by_ids(song_ids)
        for song in songs:
            if song.deleted_at is None:
                self.songs_by_id[song.id] = song
                self.status_by_id[song.id] = song.file_status
        dropped_ids = []
        for song_id in song_ids:
            if song_id in self.songs_by_id:
                self.remaining_ids.append(song_id)
            else:
                dropped_ids.append(song_id)
        if not self.remaining_ids:
            raise PermanentError(f"Songs {song_ids} do not exist")
        self.untaken_ids = list(self.remaining_ids)
        if dropped_ids:
            logger.warning(f"Work {work.id} drops the songs {dropped_ids}: they do not exist or are in the trash")
            await self.save_payload(work)

    async def save_payload(self, work: Work) -> None:
        payload = dict(work.payload)
        payload["song_ids"] = list(self.remaining_ids)
        item = {
            "id": work.id,
            "payload": payload,
        }
        async with self.session_factory() as session:
            await WorkService(session).save([item])

    def list_songs(self, song_ids: list[int]) -> list[Song]:
        songs = []
        for song_id in song_ids:
            songs.append(self.songs_by_id[song_id])
        return songs

    # region Modules

    async def offer_songs_to_modules(self, work: Work, cache_dir: Path) -> None:
        # A module that is not running (switched off or failed to start) is not asked; the work waits for it when it
        # declares the external key of a song nobody else takes
        async with self.session_factory() as session:
            try:
                for module in self.registry.get_modules_with(ModuleCapability.SONG_DOWNLOAD):
                    if not self.untaken_ids:
                        break
                    if not self.registry.is_module_running(module.name):
                        self.off_modules.append(module)
                        continue
                    await self.offer_songs_to_module(session, module, work, cache_dir)
            except Exception:
                await session.rollback()
                raise

    async def offer_songs_to_module(self, session: AsyncSession, module: Module, work: Work, cache_dir: Path) -> None:
        # The account of the call is the one of the user of the work, else the server's. The blocks of its account are
        # kept only when the module declares the external key of one of the songs offered; the refusal of the whole service
        # blocks that account and the work waits for the block to end
        call = await ModuleCallBuilder(session).build_call(module, CallPurpose.DOWNLOAD, work.user_id)
        account_id = module.find_download_account_id(call)
        offered_ids = list(self.untaken_ids)
        declared_ids = self.registry.find_declared_song_ids(self.list_songs(offered_ids), [module])
        blocks = self.registry.blocks
        with blocks.guard_module_call(module.name, account_id, work.id, len(declared_ids) > 0) as is_probe:
            result = await module.download_songs(offered_ids, call, cache_dir)

            # False: none is its own, next module
            if result is False:
                return
            taken_count = await self.consume_songs(session, module, account_id, work, result)
            if is_probe and taken_count > 0:
                blocks.end_probe_well(module.name, account_id, work.id)

    async def consume_songs(self, session: AsyncSession, module: Module, account_id: int | None, work: Work,
                            songs: AsyncIterator[tuple[Song, bool]]) -> int:
        # The songs the module takes leave the offer for the next module. Only the songs downloaded now go to meta, in
        # packs as they fill; the rest of the pack goes when the loop ends or breaks. Answers how many songs it took
        pack = []
        taken_count = 0
        try:
            async for song, is_downloaded in songs:
                if song.id not in self.untaken_ids:
                    raise ValueError(f"Module {module.name} yielded song {song.id}, which it was not asked for")
                self.untaken_ids.remove(song.id)
                taken_count += 1

                # A song that is not downloaded stays in the payload for the retry
                if song.file_status in NOT_DOWNLOADED_STATUSES:
                    self.failed_module_by_id[song.id] = module.name
                    continue
                self.remaining_ids.remove(song.id)
                await self.save_payload(work)
                if is_downloaded:
                    pack.append(song.id)
                    # The first song downloaded proves the service answers: a long pack does not hold the other works
                    self.registry.blocks.end_probe_well(module.name, account_id, work.id)
                if len(pack) >= self.pack_size:
                    await get_meta_worker().queue_songs(pack, [], work.user_id)
                    pack = []
        except (Exception, asyncio.CancelledError):
            # The songs already downloaded still go to meta: they are out of the payload and would not be sent again
            await session.rollback()
            await get_meta_worker().queue_songs(pack, [], work.user_id)
            raise
        await get_meta_worker().queue_songs(pack, [], work.user_id)
        return taken_count

    # endregion

    # region End

    async def settle_untaken_songs(self, work: Work) -> None:
        # The songs nobody took stay in the payload when a module that is switched off declares an external key of them:
        # the work is parked for it. The others are dropped with an error
        if not self.untaken_ids:
            return
        untaken_songs = self.list_songs(self.untaken_ids)
        waiting_ids = self.registry.find_declared_song_ids(untaken_songs, self.off_modules)
        for module in self.off_modules:
            if self.registry.find_declared_song_ids(untaken_songs, [module]):
                self.off_name = module.name
                break
        dropped_ids = []
        for song_id in self.untaken_ids:
            if song_id not in waiting_ids:
                dropped_ids.append(song_id)
                self.remaining_ids.remove(song_id)
        if dropped_ids:
            logger.error(f"Work {work.id} drops the songs {dropped_ids}: no module took them")
            await self.save_payload(work)

    async def restore_file_statuses(self) -> None:
        # A song the module did not download gets back the status it had; one that was in the catalog comes back ALTERED,
        # so its old file is placed again with what changed in the song meanwhile. A song that is gone or downloaded has
        # nothing to give back
        if not self.remaining_ids:
            return
        async with self.session_factory() as session:
            song_service = SongService(session)
            items = []
            for song in await song_service.find_by_ids(self.remaining_ids):
                if song.file_status not in NOT_DOWNLOADED_STATUSES:
                    continue
                restored_status = self.status_by_id[song.id]
                if restored_status in CATALOG_FILE_STATUSES:
                    restored_status = FileStatus.ALTERED
                if restored_status == song.file_status:
                    continue
                item = {
                    "id": song.id,
                    "file_status": restored_status,
                }
                items.append(item)
            if items:
                await song_service.save(items)

    async def raise_leftovers(self) -> None:
        # The failure wins over the songs that wait for a switched off module
        if self.failed_module_by_id:
            raise RuntimeError(await self.build_failure_text())
        if self.off_name is not None:
            raise ModuleOffError(f"Module {self.off_name} is switched off")

    async def build_failure_text(self) -> str:
        # The ids of every song that failed, and the comment of its module for the first ones
        failed_ids = list(self.failed_module_by_id)
        async with self.session_factory() as session:
            songs = await SongService(session).find_by_ids(failed_ids[:FAILED_ERRORS_SHOWN])
        errors = []
        for song in songs:
            comment = "no error was saved"
            module_name = self.failed_module_by_id[song.id]
            if song.module_comments is not None and module_name in song.module_comments:
                comment = song.module_comments[module_name]
            errors.append(f"song {song.id}: {comment}")
        return f"Songs {failed_ids} were not downloaded. " + "; ".join(errors)

    # endregion
