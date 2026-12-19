import shutil
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work
from ov_radio.modules.module_off_error import ModuleOffError
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class RedownloadFlow:
    # One song downloaded again by the module the user picked, from its external id. The new file is placed like any
    # other and the old one goes to the trash; then meta looks at the song again. A failed download leaves the song with
    # its old file and the status it had

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root

    async def redownload_song(self, work: Work) -> None:
        # A switched off module parks the work; the cache dir of the flow goes away whatever happens
        module_name = work.payload["module"]
        if not self.registry.is_module_running(module_name):
            raise ModuleOffError(f"Module {module_name} is switched off")
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            async with self.session_factory() as session:
                song = await self.download_song(session, module_name, work.payload["song_id"], cache_dir)
        finally:
            shutil.rmtree(cache_dir)
        await get_meta_worker().queue_songs([song.id], [])

    async def download_song(self, session: AsyncSession, module_name: str, song_id: int, cache_dir: Path) -> Song:
        song_service = SongService(session)
        songs = await song_service.find_by_ids([song_id])
        if not songs:
            raise LookupError(f"Song {song_id} does not exist")
        song = songs[0]
        download = self.registry.find_song_download(song, module_name)
        settings = await SettingService(session).get_values_by_prefix(module_name + ".")

        # The status is read before the module changes the song
        file_status = song.file_status
        module = self.registry.find_module(module_name)
        downloaded = await module.download_song(song, download["provider"], download["external_id"], session, cache_dir,
                                                settings)
        if downloaded.file_status == FileStatus.PENDING:
            return downloaded

        item = {
            "id": song_id,
            "file_status": file_status,
        }
        await song_service.save([item])
        raise RuntimeError(f"Module {module_name} could not download song {song_id} again")
