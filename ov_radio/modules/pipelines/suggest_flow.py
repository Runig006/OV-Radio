import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.base import utc_now
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.find_worker import get_find_worker

logger = logging.getLogger(__name__)

# Songs of the queue, at most, that the suggestions start from
SEED_LIMIT = 5

# Songs a module is asked for, at most
SUGGEST_LIMIT = 50

# Works to find a song queued for each song the radio is missing, at most: the finds that come back empty leave room for the
# next ones
FIND_FACTOR = 2


class SuggestFlow:
    # The first half of the autodiscover of a radio: the module of the work, only that one, says which songs it wants after
    # some songs of the queue, the seeds. For each one the queue does not have, one FIND_SONG work is queued, in its order,
    # for the FindWorker, which looks for it in the library first. With an account_user_id in the payload of the work, the
    # module is asked with the own account of that user for its service, when the user has a usable one; with None, it
    # gets no account of any user

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def suggest_songs(self, work: Work) -> None:
        radio_id = work.payload["radio_id"]
        module = self.registry.find_running_module_with(work.payload["module"], ModuleCapability.SUGGEST)
        if module is None:
            raise ModuleOffError(f"{work.payload['module']} is not a running module that suggests songs")

        # What the flow needs of the database is read once and no transaction stays open while the internet answers
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            if not await radio_service.find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its suggest ends", radio_id)
                return
            discovered_count = await radio_service.count_discovered_songs(radio_id)
            seeds = await radio_service.find_seed_songs(radio_id, SEED_LIMIT)
            queue_keys = await radio_service.find_queue_keys(radio_id)
            await session.commit()

        # The target was fixed when the work was queued: a retry continues from the discovered songs it already has
        missing_count = work.payload["target"] - discovered_count
        if missing_count <= 0:
            return
        if not seeds:
            raise PermanentError(f"Radio {radio_id} has no songs of its own to discover from")

        # The module does not know the queue: it is asked for as many more as the queue has, which may all come repeated
        seed_ids = [seed.id for seed in seeds]
        limit = min(missing_count + len(queue_keys), SUGGEST_LIMIT)
        hints = await self.ask_suggestions(module, seed_ids, limit, work.payload.get("account_user_id"))
        hints = self.drop_repeated_songs(hints, queue_keys)
        await self.queue_find_works(work, hints[:FIND_FACTOR * missing_count])

    async def ask_suggestions(self, module: Module, seed_ids: list[int], limit: int,
                              user_id: int | None) -> list[SongHint]:
        # With the own account of the user when there is a user and a usable account of the module, else without one, never
        # the server's. The context is read and its transaction ended before the internet is asked
        async with self.session_factory() as session:
            context = await ModuleContextBuilder(session).build_context(module, CallPurpose.PERSONAL, user_id, None)
            await session.commit()
            return await module.suggest_songs(seed_ids, limit, context)

    def build_song_key(self, hint: SongHint) -> tuple[str, str]:
        # The folded title and the folded first artist, empty without one. A suggestion always has its title
        artist = ""
        if hint.artists:
            artist = fold_for_search(hint.artists[0])
        return fold_for_search(hint.title), artist

    def drop_repeated_songs(self, hints: list[SongHint], queue_keys: list[tuple[str, str | None]]) -> list[SongHint]:
        # The songs that are twice, and the ones the queue has already, go out
        known_keys = set()
        for title, artist in queue_keys:
            known_keys.add((title, artist or ""))
        unique_hints = []
        for hint in hints:
            key = self.build_song_key(hint)
            if key in known_keys:
                continue
            known_keys.add(key)
            unique_hints.append(hint)
        return unique_hints

    async def queue_find_works(self, work: Work, hints: list[SongHint]) -> None:
        # One work per wanted song, in the order of the suggestions, all in one save, for the user of this work
        radio_id = work.payload["radio_id"]
        if not hints:
            logger.info("Radio %s suggest: no song to find", radio_id)
            return
        run_at = utc_now()
        items = []
        for hint in hints:
            item = {
                "type": WorkType.FIND_SONG,
                "user_id": work.user_id,
                "radio_id": radio_id,
                "payload": {
                    "radio_id": radio_id,
                    "target": work.payload["target"],
                    "wanted": hint.to_payload(),
                },
                "run_at": run_at,
            }
            items.append(item)
        async with self.session_factory() as session:
            if not await RadioService(session).find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its suggest ends", radio_id)
                return
            await WorkService(session).save(items)
        get_find_worker().wake_worker()
        logger.info("Radio %s suggest: %s songs to find", radio_id, len(items))
