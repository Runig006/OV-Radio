import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.song import FileStatus
from ov_radio.models.work import Work
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.results.find_result import FindResult
from ov_radio.modules.songs.song_finder import find_library_song, find_source_songs, find_wanted_source, is_here
from ov_radio.modules.songs.song_hint import SongHint

logger = logging.getLogger(__name__)


class FindFlow:
    # One wanted song: the song of the library that is it when there is proof, else the first song a finder found that
    # is it. A found song the library has is that one, without a download; one in the trash is never brought back, and
    # one without its file nor on its way is downloaded again only when its download failed: a missing one is left out,
    # nobody brings it. payload: wanted, the hint of the song, and account_user_id, whose own accounts the finders get

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def find_song(self, work: Work) -> FindResult:
        wanted = SongHint.from_payload(work.payload["wanted"])
        async with self.session_factory() as session:
            song = await find_library_song(session, wanted)
            await session.commit()
        if song is not None:
            return FindResult(song_id=song.id, found=None)

        if not self.registry.get_running_modules_with(ModuleCapability.FIND_SONG):
            raise ModuleOffError("No running module finds songs")
        async with self.session_factory() as session:
            found = await find_wanted_source(session, wanted, work.payload["account_user_id"])
            if found is None:
                logger.info("Find: %s not found", wanted.title)
                return FindResult(song_id=None, found=None)
            songs = await find_source_songs(session, [found])
            await session.commit()

        song = songs[0]
        if song is None:
            return FindResult(song_id=None, found=found)
        if song.deleted_at is not None:
            logger.info("Find: %s is in the trash", wanted.title)
            return FindResult(song_id=None, found=None)
        if not is_here(song) and song.file_status != FileStatus.FAILED:
            logger.info("Find: %s has no file", wanted.title)
            return FindResult(song_id=None, found=None)
        return FindResult(song_id=song.id, found=None)
