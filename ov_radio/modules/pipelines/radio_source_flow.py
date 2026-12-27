import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.payloads.import_source_payload import ImportSourcePayload
from ov_radio.modules.pipelines.payloads.radio_source_payload import RadioSourcePayload
from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.pipelines.results.radio_source_result import RadioSourceResult
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

logger = logging.getLogger(__name__)

# The step of the load of a source after it asked for its import
QUEUE_STEP = "queue"


class RadioSourceFlow:
    # Loads a source into the queue of a radio, once: it imports the source and puts its songs at the end of the queue
    # as songs of the source, as they are then: a song merged meanwhile is the one it went into. The new ones no
    # playlist has are temporary. An import that failed still queues what it got. A radio deleted meanwhile ends it
    # with nothing. payload: RadioSourcePayload

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self.session_factory = session_factory

    async def load_source(self, work: Work) -> ChildWorks | RadioSourceResult:
        payload = RadioSourcePayload.from_payload(work.payload)
        async with self.session_factory() as session:
            radios = await RadioService(session).find_plain_by_ids([payload.radio_id])
            await session.commit()
        if not radios:
            logger.info("Radio %s does not exist any more: the load of its source ends", payload.radio_id)
            return RadioSourceResult(song_ids=[])
        if payload.step is None:
            return self.start_import(payload)
        return await self.queue_imported_songs(work, payload)

    def start_import(self, payload: RadioSourcePayload) -> ChildWorks:
        import_payload = ImportSourcePayload(
            source=payload.source,
            origin=SongOrigin.SINGLE_DOWNLOAD,
            hint=None,
            account_user_id=payload.account_user_id,
        )
        child = {
            "key": "import",
            "type": WorkType.IMPORT,
            "payload": import_payload.to_payload(),
        }
        payload.step = QUEUE_STEP
        return ChildWorks(payload=payload.to_payload(), works=[child])

    async def queue_imported_songs(self, work: Work, payload: RadioSourcePayload) -> RadioSourceResult:
        async with self.session_factory() as session:
            children = await WorkService(session).find_child_works([work.id])
        imported = children[0]
        songs = []
        if imported.result is not None:
            songs = ImportResult.from_payload(imported.result).songs
        async with self.session_factory() as session:
            song_ids = await SongService(session).find_current_song_ids(songs)
            await RadioService(session).add_songs(payload.radio_id, song_ids, RadioSongOrigin.SOURCE, work.created_at)
        if imported.last_error is not None:
            raise PermanentError(imported.last_error)
        return RadioSourceResult(song_ids=song_ids)
