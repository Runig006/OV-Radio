import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry, get_module_registry
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import DURATION_TOLERANCE_SECONDS, SongHint
from ov_radio.services.crud.song_service import SongService

# The search of the songs the app wants. A wanted song is the one of the library when there is proof of it; otherwise the
# finders are asked one after another, never at once, and the first song one of them found that is the wanted one, from a
# source a download module takes, ends it. The search by hand lists the library and every finder, for the user to choose.
# Every call is of the user the search is for: their own accounts are the ones the modules get

logger = logging.getLogger(__name__)

# The songs whose file is there or on its way; FAILED and MISSING are not here
HERE_FILE_STATUSES = (*CATALOG_FILE_STATUSES, FileStatus.PENDING, FileStatus.DOWNLOADING, FileStatus.REQUESTED)

# Songs of the library the search by hand lists at most
LIBRARY_FOUND_LIMIT = 10


# region Library

async def find_library_song(session: AsyncSession, wanted: SongHint) -> Song | None:
    # Only with proof: the md5 of its file, two of its external ids, or its title, first artist and duration together with
    # one external id, or those alone when only one song matches them. A song in the trash, or one whose file is not there
    # nor on its way, is not found
    song_service = SongService(session)
    if wanted.md5 is not None:
        file_songs = await find_here_songs(song_service, await song_service.find_song_ids_by_md5(wanted.md5))
        if file_songs:
            return file_songs[0]
    counts = await count_triples_by_song_id(song_service, wanted)
    best_song = None
    for song in await find_here_songs(song_service, list(counts)):
        if counts[song.id] < 2:
            continue
        if best_song is None or counts[song.id] > counts[best_song.id]:
            best_song = song
    if best_song is not None:
        return best_song
    text_songs = await find_text_songs(song_service, wanted)
    for song in text_songs:
        if song.id in counts:
            return song
    if len(text_songs) == 1:
        return text_songs[0]
    return None


async def count_triples_by_song_id(song_service: SongService, wanted: SongHint) -> dict[int, int]:
    # How many of the external ids of the wanted song each song of the library has
    external_ids = []
    for external_id in wanted.external_ids:
        triple = {
            "provider": external_id.provider,
            "key_type": external_id.key_type,
            "external_id": external_id.external_id,
        }
        external_ids.append(triple)
    item = {
        "external_ids": external_ids,
    }
    song_id_by_triple = await song_service.find_song_ids_by_external_id_triples([item])
    counts: dict[int, int] = {}
    for song_id in song_id_by_triple.values():
        counts[song_id] = counts.get(song_id, 0) + 1
    return counts


async def find_here_songs(song_service: SongService, song_ids: list[int]) -> list[Song]:
    songs = []
    for song in await song_service.find_by_ids(song_ids):
        if is_here(song):
            songs.append(song)
    return songs


async def find_text_songs(song_service: SongService, wanted: SongHint) -> list[Song]:
    # The songs with its title, first artist and variant, and the duration of the wanted one. A wanted song without title
    # or without artists has no text to look for
    if not wanted.title or not wanted.artists:
        return []
    title_searchable = fold_for_search(wanted.title)
    artist_searchable = fold_for_search(wanted.artists[0])
    matches = await song_service.find_songs_by_title_and_artist(title_searchable, artist_searchable, wanted.variant)
    songs = []
    for song in matches:
        if is_here(song) and has_same_duration(wanted, song):
            songs.append(song)
    return songs


def is_here(song: Song) -> bool:
    return song.deleted_at is None and song.file_status in HERE_FILE_STATUSES


def has_same_duration(wanted: SongHint, song: Song) -> bool:
    # Known on both sides, or it is not proof
    if wanted.duration is None or song.duration is None:
        return False
    return abs(wanted.duration - song.duration) <= DURATION_TOLERANCE_SECONDS


async def list_library_songs(session: AsyncSession, wanted: SongHint) -> list[Song]:
    # The search by hand of the library with the words of the title and the first artist, looser than the proofs of
    # find_library_song because the user confirms
    words = []
    if wanted.title:
        words.append(wanted.title)
    if wanted.artists:
        words.append(wanted.artists[0])
    list_filter = {
        "search": " ".join(words),
        "filters": {
            "file_statuses": list(HERE_FILE_STATUSES),
        },
    }
    page = {
        "offset": 0,
        "limit": LIBRARY_FOUND_LIMIT,
    }
    result = await SongService(session).list_models(list_filter, page)
    return result["items"]


async def find_source_songs(session: AsyncSession, found_sources: list[FoundSource]) -> list[Song | None]:
    # The song of the library that has an external id of each found song, the ones in the trash too, None when no song
    # has one; in the order of the found songs, in one read
    items = []
    for found in found_sources:
        external_ids = []
        for external_id in found.hint.external_ids:
            triple = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
            }
            external_ids.append(triple)
        item = {
            "external_ids": external_ids,
        }
        items.append(item)
    song_service = SongService(session)
    song_id_by_triple = await song_service.find_song_ids_by_external_id_triples(items)
    song_by_id = {}
    for song in await song_service.find_by_ids(list(set(song_id_by_triple.values()))):
        song_by_id[song.id] = song
    songs: list[Song | None] = []
    for found in found_sources:
        songs.append(find_source_song(found, song_id_by_triple, song_by_id))
    return songs


def find_source_song(found: FoundSource, song_id_by_triple: dict[tuple[str, str, str], int],
                     song_by_id: dict[int, Song]) -> Song | None:
    for external_id in found.hint.external_ids:
        triple = (external_id.provider, external_id.key_type, external_id.external_id)
        if triple in song_id_by_triple and song_id_by_triple[triple] in song_by_id:
            return song_by_id[song_id_by_triple[triple]]
    return None

# endregion


# region Finders

def list_finders() -> list[Module]:
    # In the order of the registry, the one with more weight first
    modules = get_module_registry().get_running_modules_with(ModuleCapability.FIND_SONG)
    if not modules:
        raise InvalidInputError("No running module finds songs")
    return modules


async def find_wanted_source(session: AsyncSession, wanted: SongHint, user_id: int | None) -> FoundSource | None:
    # The first song a finder found that is the wanted one, from a source a download module takes. A finder that fails
    # leaves the search to the next one. Nobody found it: None when every finder answered, else the error of one that
    # failed, for the work to try again. The context of each finder is read and its transaction ended before the internet
    # is asked
    registry = get_module_registry()
    context_builder = ModuleContextBuilder(session)
    errors = []
    for module in list_finders():
        try:
            context = await context_builder.build_context(module, CallPurpose.PERSONAL, user_id, None)
            await session.commit()
            found_sources = await module.find_song_sources([wanted], context)
        except Exception as error:
            await session.rollback()
            logger.warning("%s could not find %s: %r", module.name, wanted.title, error)
            errors.append(error)
            continue
        for found in found_sources:
            if is_downloadable(registry, wanted, found) and wanted.is_same_song(found.hint):
                return found
    if errors:
        raise registry.choose_stop_error(errors)
    return None


def is_downloadable(registry: ModuleRegistry, wanted: SongHint, found: FoundSource) -> bool:
    # A found song of the wanted one whose source a download module takes
    return found.wanted is wanted and registry.has_source_module(found.source["type"], found.source["ref"])


async def list_found_songs(session: AsyncSession, wanted: SongHint, user_id: int) -> dict[str, Any]:
    # The search by hand: the songs of the library, and the found songs of every running finder, one answer per module,
    # each with the song of the library that has it. Nothing is saved
    finders = list_finders()
    answers = []
    for module in finders:
        answers.append(await list_module_found_songs(session, module, wanted, user_id))
    return {
        "library": await list_library_songs(session, wanted),
        "answers": answers,
    }


async def list_module_found_songs(session: AsyncSession, module: Module, wanted: SongHint,
                                  user_id: int) -> dict[str, Any]:
    # A module that fails answers its error, so the others still answer. Only the sources a download module takes are
    # listed. The context is read and its transaction ended before the internet is asked
    context = await ModuleContextBuilder(session).build_context(module, CallPurpose.PERSONAL, user_id, None)
    await session.commit()
    try:
        found_sources = await module.find_song_sources([wanted], context)
    except Exception as error:
        logger.warning("%s could not find songs of %s: %s", module.name, wanted.title, error)
        return {
            "module": module.name,
            "error": str(error),
        }
    registry = get_module_registry()
    downloadable = []
    for found in found_sources:
        if is_downloadable(registry, wanted, found):
            downloadable.append(found)
    return {
        "module": module.name,
        "found": downloadable,
        "songs": await find_source_songs(session, downloadable),
    }

# endregion
