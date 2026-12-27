import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.work import Work
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.payloads.suggest_payload import SuggestPayload
from ov_radio.modules.pipelines.results.suggest_result import SuggestResult
from ov_radio.modules.songs.song_hint import SongHint

logger = logging.getLogger(__name__)


def build_song_key(hint: SongHint) -> tuple[str, str]:
    # The folded title and the folded first artist, empty without one. A suggestion always has its title
    artist = ""
    if hint.artists:
        artist = fold_for_search(hint.artists[0])
    return fold_for_search(hint.title), artist


def drop_repeated_songs(hints: list[SongHint], known_keys: list[tuple[str, str | None]]) -> list[SongHint]:
    # The songs that are twice, and the ones of the known keys (the songs of a queue), go out
    seen_keys = set()
    for title, artist in known_keys:
        seen_keys.add((title, artist or ""))
    unique_hints = []
    for hint in hints:
        key = build_song_key(hint)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique_hints.append(hint)
    return unique_hints


class SuggestFlow:
    # The songs one module would like to hear after some songs of the library, the seeds: only the module of the work,
    # and it gives them back in its order, without repeats. With an account_user_id it is asked with the own account of
    # that user for its service, when the user has a usable one; with None, with no account of any user. payload:
    # SuggestPayload

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def suggest_songs(self, work: Work) -> SuggestResult:
        payload = SuggestPayload.from_payload(work.payload)
        module = self.registry.find_running_module_with(payload.module, ModuleCapability.SUGGEST)
        if module is None:
            raise ModuleOffError(f"{payload.module} is not a running module that suggests songs")
        hints = await self.ask_suggestions(module, payload.seed_ids, payload.limit, payload.account_user_id)
        return SuggestResult(hints=drop_repeated_songs(hints, []))

    async def ask_suggestions(self, module: Module, seed_ids: list[int], limit: int,
                              user_id: int | None) -> list[SongHint]:
        # With the own account of the user when there is a user and a usable account of the module, else without one,
        # never the server's. The context is read and its transaction ended before the internet is asked
        async with self.session_factory() as session:
            context = await ModuleContextBuilder(session).build_context(module, CallPurpose.PERSONAL, user_id, None)
            await session.commit()
            return await module.suggest_songs(seed_ids, limit, context)
