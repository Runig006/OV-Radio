import logging
from datetime import timedelta

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.work import Work
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.songs.song_finder import find_wanted_song
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService

logger = logging.getLogger(__name__)


class FindFlow:
    # The second half of the autodiscover of a radio: one wanted song goes through the chain of finders and to the end of
    # the queue, committed and announced. A new song is temporary: it expires in radios.song_hours. The works of one radio
    # run side by side, so the queue is only added to up to the target of the work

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
            discovered_count = await radio_service.count_songs(radio_id, [RadioSongOrigin.DISCOVERED])
            await session.commit()
        if discovered_count >= work.payload["target"]:
            return
        if not self.registry.get_running_modules_with(ModuleCapability.FIND_SONG):
            raise ModuleOffError("No running module finds songs")

        wanted = self.build_wanted_song(work.payload["wanted"])
        song = await self.find_song(wanted, work.user_id)
        if song is None:
            logger.info("Radio %s find: %s not found", radio_id, wanted.title)
            return
        await self.add_found_song(radio_id, work.payload["target"], song)

    def build_wanted_song(self, wanted: dict) -> Song:
        # The temporary song the suggestion was, never saved
        external_ids = []
        for stored in wanted["external_ids"]:
            external_id = SongExternalId(
                provider=stored["provider"],
                key_type=stored["key_type"],
                external_id=stored["external_id"],
                source=stored["source"],
            )
            external_ids.append(external_id)
        return Song(
            title=wanted["title"],
            variant=wanted["variant"],
            duration=wanted["duration"],
            info_hint=wanted["info_hint"],
            external_ids=external_ids,
        )

    async def add_found_song(self, radio_id: int, target: int, song: Song) -> None:
        # To the end of the queue unless the queue has the target already, which other finds of the radio may have reached
        # while this one searched
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            try:
                await radio_service.add_songs(radio_id, [song.id], RadioSongOrigin.DISCOVERED, target)
            except NotFoundError:
                if not await radio_service.find_plain_by_ids([radio_id]):
                    logger.info("Radio %s does not exist any more: its find ends", radio_id)
                    return
                raise

    async def find_song(self, wanted: Song, user_id: int | None) -> Song | None:
        # A new song is temporary; a temporary one that existed has its time extended, one that was permanent is as it is.
        # A song in the trash is not found
        async with self.session_factory() as session:
            song_hours = await SettingService(session).get_value("radios.song_hours")
            expires_at = utc_now() + timedelta(hours=song_hours)
            song = await find_wanted_song(session, wanted, expires_at, user_id)
            if song is None or song.deleted_at is not None:
                return None
            if song.expires_at is not None:
                item = {
                    "id": song.id,
                    "expires_at": expires_at,
                }
                await SongService(session).save([item])
            return song
