from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus
from ov_radio.models.work import Work
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.download_flow import DownloadFlow
from ov_radio.services.crud.song_service import SongService

# The statuses a module leaves a song in when it did not download it: still asked for, cut short, or failed
NOT_DOWNLOADED_STATUSES = (FileStatus.REQUESTED, FileStatus.DOWNLOADING, FileStatus.FAILED)


class RedownloadFlow:
    # One song downloaded again by the module the user picked: the module builds a source from an external id of the
    # song, and DownloadFlow downloads it like any other and places the new file. A download that did not happen leaves
    # the song with its old file and the status it had, and why in the comment of the module; the error goes on to the
    # worker. A download cut short (the downloads paused, the app stopped) does not happen either

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry,
                 download_flow: DownloadFlow) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.download_flow = download_flow

    async def redownload_song(self, work: Work) -> None:
        module_name = work.payload["module"]
        if not self.registry.is_module_running(module_name):
            raise ModuleOffError(f"Module {module_name} is switched off")
        song_id = work.payload["song_id"]
        async with self.session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        if not songs:
            raise LookupError(f"Song {song_id} does not exist")
        song = songs[0]
        download = self.registry.find_song_download(song, module_name)
        module = self.registry.find_module(module_name)
        source = module.build_song_source(download["provider"], download["key_type"], download["external_id"])

        # The status is read before the song changes; from REQUESTED on, whatever ends the download gives it back, a
        # cancel too
        file_status = song.file_status
        await self.save_file_status(song_id, FileStatus.REQUESTED)
        try:
            await self.download_flow.download_source(work, source, song.origin)
        except BaseException:
            await self.restore_unless_downloaded(song_id, file_status)
            raise
        is_downloaded = await self.restore_unless_downloaded(song_id, file_status)
        if not is_downloaded:
            raise RuntimeError(f"Song {song_id} was not downloaded again")

    async def save_file_status(self, song_id: int, file_status: int) -> None:
        async with self.session_factory() as session:
            item = {
                "id": song_id,
                "file_status": file_status,
            }
            await SongService(session).save([item])

    async def restore_unless_downloaded(self, song_id: int, file_status: int) -> bool:
        # A song the module did not download gets back the status it had; one that was in the catalog comes back ALTERED,
        # so its old file is placed again with what changed in the song meanwhile. True when there is nothing to give
        # back: the song was downloaded, or it is gone
        async with self.session_factory() as session:
            song_service = SongService(session)
            songs = await song_service.find_by_ids([song_id])
            if not songs or songs[0].file_status not in NOT_DOWNLOADED_STATUSES:
                return True
            restored_status = file_status
            if file_status in CATALOG_FILE_STATUSES:
                restored_status = FileStatus.ALTERED
            item = {
                "id": song_id,
                "file_status": restored_status,
            }
            await song_service.save([item])
        return False
