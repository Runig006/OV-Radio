import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.payloads.song_download_payload import SongDownloadPayload
from ov_radio.modules.pipelines.results.song_download_result import SongDownloadResult
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

logger = logging.getLogger(__name__)

# The statuses a module leaves a song in when it did not download it: still asked for, cut short, or failed
NOT_DOWNLOADED_STATUSES = (FileStatus.REQUESTED, FileStatus.DOWNLOADING, FileStatus.FAILED)


class SongDownloadFlow:
    # Downloads the songs of a work, a pack of them: the modules are asked by priority with the songs nobody downloaded
    # yet, and each takes the ones it can download. A song a module fails goes to the next one, and so do the ones of a
    # module that fails whole or is refused by its service. A song that ends (downloaded, here already, failed in every
    # module or dropped) leaves the payload and goes into the result kept there, so a pause, a block or a retry never
    # does it twice. The pack is not set REQUESTED: a placed song stays playable until its own download starts. However
    # the flow ends, the songs not done get back the status they had, and a song of the catalog that failed comes back
    # ALTERED with its old file. payload: SongDownloadPayload

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root

        # The songs of the work as they were read when it started, and the status each had
        self.songs_by_id: dict[int, Song] = {}
        self.status_by_id: dict[int, int] = {}

        # The payload: the songs not done yet and the user whose accounts the modules use. The untaken are the ones no
        # module downloaded so far
        self.remaining_ids: list[int] = []
        self.account_user_id: int | None = None
        self.untaken_ids: list[int] = []

        # What the work gives back, the songs of earlier attempts too, and the songs that failed in this one
        self.result = SongDownloadResult(downloaded_ids=[], here_ids=[], failed={}, dropped_ids=[])
        self.failed_ids: list[int] = []

        # Why each module failed a song, by song id and module name, and the modules that could not be asked to the end,
        # by name, with their error: switched off, blocked or failed whole
        self.failures_by_song_id: dict[int, dict[str, str]] = {}
        self.stop_error_by_module_name: dict[str, Exception] = {}

    async def download_songs(self, work: Work) -> SongDownloadResult:
        # The cache dir of the flow goes away whatever happens; the songs that wait for a module leave the work with the
        # error of that module, to wait or to try again
        await self.load_songs(work)
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            try:
                await self.offer_songs_to_modules(work, cache_dir)
            except BaseException:
                await self.restore_file_statuses()
                raise
            stop_errors = await self.settle_untaken_songs(work)
            await self.restore_file_statuses()
        finally:
            shutil.rmtree(cache_dir)
        if stop_errors:
            raise self.registry.choose_stop_error(stop_errors)
        return self.result

    async def load_songs(self, work: Work) -> None:
        # The songs that do not exist or are in the trash are dropped
        payload = SongDownloadPayload.from_payload(work.payload)
        if payload.result is not None:
            self.result = payload.result
        self.account_user_id = payload.account_user_id
        song_ids = payload.song_ids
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
        self.untaken_ids = list(self.remaining_ids)
        if dropped_ids:
            logger.warning(f"Work {work.id} drops the songs {dropped_ids}: they do not exist or are in the trash")
            self.result.dropped_ids.extend(dropped_ids)
            await self.save_payload(work)

    async def save_payload(self, work: Work) -> None:
        payload = SongDownloadPayload(
            song_ids=self.remaining_ids,
            account_user_id=self.account_user_id,
            result=self.result,
        )
        item = {
            "id": work.id,
            "payload": payload.to_payload(),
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
        # A module that is not running (switched off or failed to start) is not asked. One that fails whole or is refused
        # by its service leaves the songs it did not do to the next ones
        async with self.session_factory() as session:
            for module in self.registry.get_modules_with(ModuleCapability.DOWNLOAD_SONG):
                if not self.untaken_ids:
                    break
                if not self.registry.is_module_running(module.name):
                    self.stop_error_by_module_name[module.name] = ModuleOffError(f"Module {module.name} is switched off")
                    continue
                try:
                    await self.offer_songs_to_module(session, module, work, cache_dir)
                except ModuleBlockedError as error:
                    # The block has its own log
                    await session.rollback()
                    self.stop_error_by_module_name[module.name] = error
                except Exception as error:
                    await session.rollback()
                    logger.warning(f"Work {work.id}: module {module.name} failed with its songs: {error!r}")
                    self.stop_error_by_module_name[module.name] = error

    async def offer_songs_to_module(self, session: AsyncSession, module: Module, work: Work, cache_dir: Path) -> None:
        # The module is offered only the songs that carry an external id of a key it declares; none, and the next module
        # is asked. The refusal of the whole service blocks the account of the call. Each module has its own cache dir,
        # so none finds the files another one left halfway
        declared_ids = self.registry.find_declared_song_ids(self.list_songs(self.untaken_ids), [module])
        if not declared_ids:
            return
        module_cache_dir = cache_dir / module.name
        module_cache_dir.mkdir(exist_ok=True)
        context = await ModuleContextBuilder(session).build_context(module, CallPurpose.DOWNLOAD,
                                                                   self.account_user_id, module_cache_dir)
        # No transaction stays open while the service of the module answers
        await session.commit()
        account_id = module.find_download_account_id(context)
        blocks = self.registry.blocks
        with blocks.guard_module_call(module.name, account_id, work.id) as is_probe:
            songs = module.download_songs(declared_ids, context)
            taken_count = await self.consume_songs(module, account_id, work, songs)
            if is_probe and taken_count > 0:
                blocks.end_probe_well(module.name, account_id, work.id)

    async def consume_songs(self, module: Module, account_id: int | None, work: Work,
                            songs: AsyncIterator[tuple[Song, bool]]) -> int:
        # The songs the module has or downloads leave the offer for the next module and the payload. A song left
        # REQUESTED, DOWNLOADING or FAILED failed, with the comment of the module as why, and stays for the next one.
        # Answers how many songs it took
        taken_count = 0
        async for song, is_downloaded in songs:
            if song.id not in self.untaken_ids:
                raise ValueError(f"Module {module.name} yielded song {song.id}, which it was not asked for")
            taken_count += 1
            if song.file_status in NOT_DOWNLOADED_STATUSES:
                failures = self.failures_by_song_id.setdefault(song.id, {})
                failures[module.name] = self.read_failure(song, module)
                continue
            self.untaken_ids.remove(song.id)
            self.remaining_ids.remove(song.id)
            if is_downloaded:
                self.result.downloaded_ids.append(song.id)
                # The first song downloaded proves the service answers: a long pack does not hold the other works
                self.registry.blocks.end_probe_well(module.name, account_id, work.id)
            else:
                self.result.here_ids.append(song.id)
            await self.save_payload(work)
        return taken_count

    def read_failure(self, song: Song, module: Module) -> str:
        if song.module_comments is not None and module.name in song.module_comments:
            return song.module_comments[module.name]
        return "no error was saved"

    # endregion

    # region End

    async def settle_untaken_songs(self, work: Work) -> list[Exception]:
        # A song nobody downloaded stays in the payload when a module that declares an external key of it was blocked or
        # failed whole, or is switched off and no other one failed the song. Else it failed, with why in each module, or
        # is dropped when no module took it. Answers the errors the songs that stay wait for
        stop_errors = []
        dropped_ids = []
        for song in self.list_songs(self.untaken_ids):
            song_errors = self.list_song_stop_errors(song)
            if song_errors:
                stop_errors.extend(song_errors)
                continue
            self.remaining_ids.remove(song.id)
            if song.id in self.failures_by_song_id:
                self.result.failed[song.id] = self.registry.join_module_errors(self.failures_by_song_id[song.id])
                self.failed_ids.append(song.id)
            else:
                dropped_ids.append(song.id)
        if dropped_ids:
            logger.error(f"Work {work.id} drops the songs {dropped_ids}: no module took them")
            self.result.dropped_ids.extend(dropped_ids)
        if self.untaken_ids:
            await self.save_payload(work)
        return stop_errors

    def list_song_stop_errors(self, song: Song) -> list[Exception]:
        # A module that is switched off does not hold a song another one failed
        errors = []
        for name, error in self.stop_error_by_module_name.items():
            if isinstance(error, ModuleOffError) and song.id in self.failures_by_song_id:
                continue
            if self.registry.is_song_declared(song, [self.registry.find_module(name)]):
                errors.append(error)
        return errors

    async def restore_file_statuses(self) -> None:
        # A song not done gets back the status it had and a failed one stays FAILED, but one that was in the catalog
        # comes back ALTERED, so its old file is placed again with what changed in the song meanwhile. A song that is
        # gone or downloaded has nothing to give back
        song_ids = self.remaining_ids + self.failed_ids
        if not song_ids:
            return
        async with self.session_factory() as session:
            song_service = SongService(session)
            items = []
            for song in await song_service.find_by_ids(song_ids):
                if song.file_status not in NOT_DOWNLOADED_STATUSES:
                    continue
                restored_status = self.status_by_id[song.id]
                if restored_status in CATALOG_FILE_STATUSES:
                    restored_status = FileStatus.ALTERED
                elif song.id in self.failed_ids:
                    continue
                if restored_status == song.file_status:
                    continue
                item = {
                    "id": song.id,
                    "file_status": restored_status,
                }
                items.append(item)
            if items:
                await song_service.save(items)

    # endregion
