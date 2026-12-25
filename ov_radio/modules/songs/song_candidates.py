import asyncio
import logging
from dataclasses import asdict
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

# The search of one song of the library by hand in the modules that identify songs, for when the automatic one is not
# trusted, and the candidate the user chooses: the module writes it into the song and meta does the song again

logger = logging.getLogger(__name__)


def find_running_identify_module(name: str) -> Module:
    return list_running_identify_modules(name)[0]


def list_running_identify_modules(name: str | None) -> list[Module]:
    # Without a name, every running one in the order of the registry: the one with more weight first
    modules = get_module_registry().get_running_modules_with(ModuleCapability.IDENTIFY_SONG)
    if not modules:
        raise InvalidInputError("No running module identifies songs")
    if name is None:
        return modules
    for module in modules:
        if module.name == name:
            return [module]
    raise InvalidInputError(f"{name} is not a running module that identifies songs")


def is_written(text: str | None) -> bool:
    return text is not None and text.strip() != ""


async def check_song_for_search(session: AsyncSession, song_id: int) -> None:
    # A song the modules may search and write into: it exists, it is not in the trash and its metadata is not blocked
    if await SongService(session).find_meta_songs([song_id]):
        return
    if not await SongService(session).find_by_ids([song_id]):
        raise NotFoundError(f"Song {song_id} does not exist")
    raise InvalidInputError(f"Song {song_id} is deleted or has its metadata blocked")


async def load_artist_names(session: AsyncSession, artist_ids: list[int]) -> list[str]:
    # The names of the artists in the order written; the first one is the primary
    artists = await ArtistService(session).find_by_ids(artist_ids)
    name_by_id = {}
    for artist in artists:
        name_by_id[artist.id] = artist.name
    names = []
    for artist_id in artist_ids:
        if artist_id not in name_by_id:
            raise NotFoundError(f"Artist {artist_id} does not exist")
        names.append(name_by_id[artist_id])
    return names


async def load_album_name(session: AsyncSession, album_id: int) -> str:
    albums = await AlbumService(session).find_by_ids([album_id])
    if not albums:
        raise NotFoundError(f"Album {album_id} does not exist")
    return albums[0].name


async def build_written_hint(session: AsyncSession, title: str | None, artist_ids: list[int] | None, artist: str | None,
                             album_id: int | None, album: str | None) -> SongHint:
    # What the user wrote, for the module to put over what the song has: an artist or album that exists goes by its name,
    # a written name as it is. What is not written is none
    written = SongHint()
    if is_written(title):
        written.title = title.strip()
    if artist_ids:
        written.artists = await load_artist_names(session, artist_ids)
    elif is_written(artist):
        written.artists = [artist.strip()]
    if album_id is not None:
        written.album = await load_album_name(session, album_id)
    elif is_written(album):
        written.album = album.strip()
    return written


async def find_song_candidates(session: AsyncSession, song_id: int, module_name: str | None, title: str | None,
                               artist_ids: list[int] | None, artist: str | None, album_id: int | None,
                               album: str | None) -> list[dict[str, Any]]:
    # One answer per module, in the order of the registry, all searched at once: its candidates, or its error. A module
    # that fails does not fail the others; the user chooses among what came
    modules = list_running_identify_modules(module_name)
    await check_song_for_search(session, song_id)
    written = await build_written_hint(session, title, artist_ids, artist, album_id, album)
    await session.commit()
    searches = []
    for module in modules:
        searches.append(search_module(module, song_id, written))
    return list(await asyncio.gather(*searches))


async def search_module(module: Module, song_id: int, written: SongHint) -> dict[str, Any]:
    # The modules search at once, so each one has a session of its own. Meta calls: no account
    answer: dict[str, Any] = {
        "module": module.name,
        "candidates": [],
        "error": None,
    }
    try:
        async with session_factory() as session:
            context = await ModuleContextBuilder(session).build_context(module, CallPurpose.META, None, None)
            candidates = await module.find_song_candidates(song_id, written, context)
            await session.commit()
    except Exception as error:
        logger.warning("%s could not search song %s: %s", module.name, song_id, error)
        answer["error"] = str(error)
        return answer
    registry = get_module_registry()
    for candidate in candidates:
        item = asdict(candidate)
        values = registry.read_external_id(candidate.provider, candidate.key_type, candidate.external_id)
        external_key = registry.find_external_key(candidate.provider)
        item["url"] = external_key.build_external_url(candidate.key_type, values)
        answer["candidates"].append(item)
    return answer


async def pick_song_candidate(session: AsyncSession, song_id: int, module_name: str, candidate: SongCandidate,
                              user_id: int) -> None:
    module = find_running_identify_module(module_name)
    if candidate.provider not in module.EXTERNAL_KEYS:
        raise InvalidInputError(f"{module.name} does not write {candidate.provider} ids")
    if candidate.key_type not in module.EXTERNAL_KEYS[candidate.provider]["key_types"]:
        raise InvalidInputError(f"{module.name} does not write {candidate.provider} ids of the type {candidate.key_type}")
    await check_song_for_search(session, song_id)
    context = await ModuleContextBuilder(session).build_context(module, CallPurpose.META, None, None)
    # The module locks the song until it saves, so the song is decided as it is then; the lock ends with this commit, so
    # the meta worker can take its own
    await module.pick_song_candidate(song_id, candidate, context)
    await session.commit()
    # Every running meta module, as after a download: each one decides what to do with the song
    await get_meta_worker().queue_songs([song_id], [], user_id)
