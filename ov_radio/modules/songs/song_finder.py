import logging
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import FileStatus, Song
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_call_builder import ModuleCallBuilder
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.song_service import SongService
from ov_radio.workers.pipelines.download_worker import get_download_worker

# The chain of the modules that find a song the app wants: they are asked one after another, never at once, and the first
# one that answers a song ends it. The download of a song a module saved for it is queued here. The search by hand asks
# every one of them, and the song the user chooses is added by the module that listed it. Every call is of the user the
# search is for: their own accounts are the ones the modules get

logger = logging.getLogger(__name__)


async def find_wanted_song(session: AsyncSession, wanted: Song, expires_at: datetime | None,
                           user_id: int | None) -> Song | None:
    # In the order of the registry, the one with more weight first; None when no module finds the song
    modules = get_module_registry().get_running_modules_with(ModuleCapability.FIND_SONG)
    if not modules:
        raise InvalidInputError("No running module finds songs")
    call_builder = ModuleCallBuilder(session)
    for module in modules:
        call = await call_builder.build_call(module, CallPurpose.PERSONAL, user_id)
        song = await module.find_song(wanted, expires_at, call)
        if song is None:
            continue
        if song.file_status == FileStatus.REQUESTED:
            await queue_requested_song(session, song, user_id)
        return song
    return None


async def queue_requested_song(session: AsyncSession, song: Song, user_id: int | None) -> None:
    # The song of the user goes to the download of songs, which asks the modules in their order; the same song waiting or
    # running is not queued again, whoever asks: the first stays. The song was saved and committed by the module, so the
    # worker sees it. It is read again because its external ids are not loaded
    songs = await SongService(session).find_by_ids([song.id])
    registry = get_module_registry()
    if not registry.find_declared_song_ids(songs, registry.get_running_modules_with(ModuleCapability.SONG_DOWNLOAD)):
        raise LookupError(f"No running module downloads song {song.id}")
    await get_download_worker().queue_songs([song.id], user_id)


async def list_found_songs(session: AsyncSession, wanted: Song, user_id: int) -> list[dict[str, Any]]:
    # The songs of every running module that finds songs, one answer per module, for the user to choose. Nothing is saved
    modules = get_module_registry().get_running_modules_with(ModuleCapability.FIND_SONG)
    if not modules:
        raise InvalidInputError("No running module finds songs")
    answers = []
    for module in modules:
        answers.append(await list_module_found_songs(session, module, wanted, user_id))
    return answers


async def list_module_found_songs(session: AsyncSession, module: Module, wanted: Song, user_id: int) -> dict[str, Any]:
    # A module that fails answers its error, so the others still answer
    call = await ModuleCallBuilder(session).build_call(module, CallPurpose.PERSONAL, user_id)
    try:
        songs = await module.list_found_songs(wanted, call)
    except Exception as error:
        logger.warning("%s could not list found songs of %s: %s", module.name, wanted.title, error)
        return {
            "module": module.name,
            "error": str(error),
        }
    return {
        "module": module.name,
        "songs": songs,
    }


async def add_found_song(session: AsyncSession, module_name: str, found: Song, user_id: int) -> Song:
    # The song the user chose, added by the module that listed it; a new one is saved REQUESTED and its download queued
    modules = get_module_registry().get_running_modules_with(ModuleCapability.FIND_SONG)
    for module in modules:
        if module.name != module_name:
            continue
        call = await ModuleCallBuilder(session).build_call(module, CallPurpose.PERSONAL, user_id)
        song = await module.add_found_song(found, call)
        if song.file_status == FileStatus.REQUESTED:
            await queue_requested_song(session, song, user_id)
        return song
    raise InvalidInputError(f"{module_name} is not a running module that finds songs")
