import logging
from datetime import timedelta

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.database import lock_for_save
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import utc_now
from ov_radio.models.radio import Radio
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_finder import find_library_song, find_source_songs, find_wanted_source, is_here
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker

logger = logging.getLogger(__name__)


class FindFlow:
    # The second half of the autodiscover of a radio: one wanted song is looked for in the library first, then through the
    # finders. A song of the library goes to the end of the queue now, committed and announced, with its time extended
    # when it is temporary. A source found for it becomes a download of the radio, whose song goes to the queue when the
    # download saves it, temporary when it is new: it expires in radios.song_hours. The works of one radio run side by
    # side, so the queue is only added to up to the target of the work, the downloads on their way counted

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def find_radio_song(self, work: Work) -> None:
        radio_id = work.payload["radio_id"]
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            if not await radio_service.find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its find ends", radio_id)
                return
            discovered_count = await radio_service.count_discovered_songs(radio_id)
            await session.commit()
        if discovered_count >= work.payload["target"]:
            return

        wanted = SongHint.from_payload(work.payload["wanted"])
        async with self.session_factory() as session:
            song = await find_library_song(session, wanted)
            await session.commit()
        if song is not None:
            await self.add_library_song(radio_id, work.payload["target"], song)
            return

        if not self.registry.get_running_modules_with(ModuleCapability.FIND_SONG):
            raise ModuleOffError("No running module finds songs")
        async with self.session_factory() as session:
            found = await find_wanted_source(session, wanted, work.user_id)
            if found is None:
                logger.info("Radio %s find: %s not found", radio_id, wanted.title)
                return
            songs = await find_source_songs(session, [found])
            await session.commit()

        # A found song the library has is that one, without a download; one in the trash is never brought back. One without
        # its file nor on its way is downloaded again when its download failed; a missing one is left out, nobody brings it
        song = songs[0]
        if song is None:
            await self.queue_download(work, found)
            return
        if song.deleted_at is not None:
            logger.info("Radio %s find: %s is in the trash", radio_id, wanted.title)
            return
        if not is_here(song):
            if song.file_status == FileStatus.FAILED:
                await self.queue_download(work, found)
            else:
                logger.info("Radio %s find: %s has no file", radio_id, wanted.title)
            return
        await self.add_library_song(radio_id, work.payload["target"], song)

    async def add_library_song(self, radio_id: int, target: int, song: Song) -> None:
        # To the end of the queue unless the discover has its songs already, which other finds of the radio may have reached
        # while this one searched: with the lock of add_songs held to the commit, the queue and the downloads on their way
        # are counted again, as queue_download does. A temporary song has its time extended; a permanent one is as it is
        async with self.session_factory() as session:
            await lock_for_save(session, Radio.__tablename__)
            radio_service = RadioService(session)
            if not await radio_service.find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its find ends", radio_id)
                return
            if await radio_service.count_discovered_songs(radio_id) >= target:
                logger.info("Radio %s find: %s not added, the discover has its songs", radio_id, song.title)
                return
            if song.expires_at is not None:
                song_hours = await SettingService(session).get_value("radios.song_hours")
                item = {
                    "id": song.id,
                    "expires_at": utc_now() + timedelta(hours=song_hours),
                }
                await SongService(session).save([item])
            try:
                await radio_service.add_songs(radio_id, [song.id], RadioSongOrigin.DISCOVERED, target)
            except NotFoundError:
                if not await radio_service.find_plain_by_ids([radio_id]):
                    logger.info("Radio %s does not exist any more: its find ends", radio_id)
                    return
                raise

    async def queue_download(self, work: Work, found: FoundSource) -> None:
        # The download of the radio, with the target of the discover and what the finder believes the song is; the same one
        # waiting or running is not queued twice. The finds of the radio run side by side: with the lock of add_songs held
        # to the commit, the queue and the downloads on their way are counted again, so two finds never both take the
        # last room
        radio_id = work.payload["radio_id"]
        payload = {
            "type": found.source["type"],
            "ref": found.source["ref"],
            "radio_id": radio_id,
            "target": work.payload["target"],
            "hint": found.hint.to_payload(),
        }
        async with self.session_factory() as session:
            await lock_for_save(session, Radio.__tablename__)
            radio_service = RadioService(session)
            if not await radio_service.find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its find ends", radio_id)
                return
            if await radio_service.count_discovered_songs(radio_id) >= work.payload["target"]:
                logger.info("Radio %s find: %s not queued, the discover has its songs", radio_id, found.hint.title)
                return
            work_service = WorkService(session)
            if await work_service.find_download_work(WorkType.DOWNLOAD, payload) is not None:
                return
            item = {
                "type": WorkType.DOWNLOAD,
                "user_id": work.user_id,
                "radio_id": radio_id,
                "payload": payload,
                "run_at": utc_now(),
            }
            await work_service.save([item])
        get_download_worker().wake_worker()
        logger.info("Radio %s find: %s queued for download", radio_id, found.hint.title)
