import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module import Module
from ov_radio.modules.module_call_builder import ModuleCallBuilder
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.find_worker import get_find_worker

logger = logging.getLogger(__name__)

# Songs of the queue, at most, that the suggestions start from
SEED_LIMIT = 5

# Works to find a song queued for each song the radio is missing, at most: the finds that come back empty leave room for the
# next ones
FIND_FACTOR = 2


class SuggestFlow:
    # The first half of the autodiscover of a radio: every module that suggests songs says which ones it wants after some
    # songs of the queue, the answers are mixed one of each in turn, and one FIND_SONG work per wanted song is queued, in
    # that order, for the FindWorker. With an account_user_id in the payload of the work, each module is asked with the own
    # account of that user for its service, when the user has a usable one; with None, no module gets an account of any user

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def suggest_songs(self, work: Work) -> None:
        radio_id = work.payload["radio_id"]
        suggest_modules = self.registry.get_running_modules_with(ModuleCapability.SUGGEST)
        if not suggest_modules:
            raise ModuleOffError("No running module suggests songs")
        if not self.registry.get_running_modules_with(ModuleCapability.FIND_SONG):
            raise ModuleOffError("No running module finds songs")

        # What the flow needs of the database is read once and no transaction stays open while the internet answers
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            if not await radio_service.find_plain_by_ids([radio_id]):
                logger.info("Radio %s does not exist any more: its suggest ends", radio_id)
                return
            discovered_count = await radio_service.count_songs(radio_id, [RadioSongOrigin.DISCOVERED])
            seeds = await radio_service.find_seed_songs(radio_id, SEED_LIMIT)
            queue_keys = await radio_service.find_queue_keys(radio_id)
            seed_songs = []
            for seed in seeds:
                seed_songs.append(self.build_seed_song(seed))
            await session.commit()

        # The target was fixed when the work was queued: a retry continues from the discovered songs it already has
        missing_count = work.payload["target"] - discovered_count
        if missing_count <= 0:
            return
        if not seed_songs:
            raise PermanentError(f"Radio {radio_id} has no songs of its own to discover from")

        account_user_id = work.payload.get("account_user_id")
        answers, errors = await self.ask_suggestions(suggest_modules, seed_songs, missing_count, account_user_id)
        if not answers and errors:
            raise RuntimeError("Every suggestion failed: " + "; ".join(errors))
        wanted_songs = self.drop_repeated_songs(self.interleave_answers(answers), queue_keys)
        await self.queue_find_works(work, wanted_songs[:FIND_FACTOR * missing_count])

    def build_seed_song(self, song: Song) -> Song:
        # The seed as a temporary song, like the wanted ones of find_song: the artists go as names in its info_hint
        artists = []
        for artist_song in song.artist_songs:
            artists.append(artist_song.artist.name)
        if not artists:
            artists = SongHint.from_info_hint(song.info_hint).artists
        hint = SongHint(
            title=song.title,
            artists=artists,
        )
        external_ids = []
        for stored in song.external_ids:
            external_id = SongExternalId(
                provider=stored.provider,
                key_type=stored.key_type,
                external_id=stored.external_id,
                source=stored.source,
            )
            external_ids.append(external_id)
        return Song(
            title=song.title,
            variant=song.variant,
            duration=song.duration,
            info_hint=hint.to_info_hint(),
            external_ids=external_ids,
        )

    async def ask_suggestions(self, modules: list[Module], seeds: list[Song], limit: int,
                              user_id: int | None) -> tuple[list[list[Song]], list[str]]:
        # Each module is asked for each seed, with the own account of the user when there is a user and a usable account of
        # the module, else without one, never the server's; one that fails is logged and the others go on. The answers and
        # the errors. The call is read and its transaction ended before the internet is asked
        answers = []
        errors = []
        for seed in seeds:
            for module in modules:
                try:
                    async with self.session_factory() as session:
                        call = await ModuleCallBuilder(session).build_call(module, CallPurpose.PERSONAL, user_id)
                        await session.commit()
                        answers.append(await module.suggest_songs(seed, limit, call))
                except Exception as error:
                    logger.warning("%s could not suggest songs after %s: %s", module.name, seed.title, error)
                    errors.append(f"{module.name}: {error}")
        return answers, errors

    def interleave_answers(self, answers: list[list[Song]]) -> list[Song]:
        # One song of each answer in turn, then the next ones
        longest = 0
        for answer in answers:
            longest = max(longest, len(answer))
        songs = []
        for position in range(longest):
            for answer in answers:
                if position < len(answer):
                    songs.append(answer[position])
        return songs

    def build_song_key(self, song: Song) -> tuple[str, str]:
        # The folded title and the folded first artist, empty without one
        artists = SongHint.from_info_hint(song.info_hint).artists
        artist = ""
        if artists:
            artist = fold_for_search(artists[0])
        return fold_for_search(song.title), artist

    def drop_repeated_songs(self, songs: list[Song], queue_keys: list[tuple[str, str | None]]) -> list[Song]:
        # The songs that are twice, and the ones the queue has already, go out
        known_keys = set()
        for title, artist in queue_keys:
            known_keys.add((title, artist or ""))
        unique_songs = []
        for song in songs:
            key = self.build_song_key(song)
            if key in known_keys:
                continue
            known_keys.add(key)
            unique_songs.append(song)
        return unique_songs

    async def queue_find_works(self, work: Work, wanted_songs: list[Song]) -> None:
        # One work per wanted song, in the order of the suggestions, all in one save, for the user of this work
        radio_id = work.payload["radio_id"]
        if not wanted_songs:
            logger.info("Radio %s suggest: no song to find", radio_id)
            return
        run_at = utc_now()
        items = []
        for wanted in wanted_songs:
            item = {
                "type": WorkType.FIND_SONG,
                "user_id": work.user_id,
                "radio_id": radio_id,
                "payload": {
                    "radio_id": radio_id,
                    "target": work.payload["target"],
                    "wanted": self.build_wanted_payload(wanted),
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

    def build_wanted_payload(self, wanted: Song) -> dict:
        # What the FindWorker needs to build the temporary song again
        external_ids = []
        for external_id in wanted.external_ids:
            item = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
                "source": external_id.source,
            }
            external_ids.append(item)
        return {
            "title": wanted.title,
            "variant": wanted.variant,
            "duration": wanted.duration,
            "info_hint": wanted.info_hint,
            "external_ids": external_ids,
        }
