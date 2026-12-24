import asyncio
import logging
from dataclasses import asdict
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import Song
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_call_builder import ModuleCallBuilder
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

# The search of one song by hand in the modules that find songs, for when the automatic one is not trusted, and the
# candidate the user chooses: the module writes it into the song and meta does the song again

logger = logging.getLogger(__name__)


def find_running_find_module(name: str) -> Module:
    return list_running_find_modules(name)[0]


def list_running_find_modules(name: str | None) -> list[Module]:
    # Without a name, every running one in the order of the registry: the one with more weight first
    modules = get_module_registry().get_running_modules_with(ModuleCapability.FIND_META)
    if not modules:
        raise InvalidInputError("No running module finds songs")
    if name is None:
        return modules
    for module in modules:
        if module.name == name:
            return [module]
    raise InvalidInputError(f"{name} is not a running module that finds songs")


def is_written(text: str | None) -> bool:
    return text is not None and text.strip() != ""


async def load_song_for_search(session: AsyncSession, song_id: int) -> Song:
    songs = await SongService(session).find_meta_songs([song_id])
    if songs:
        return songs[0]
    existing = await SongService(session).find_by_ids([song_id])
    if not existing:
        raise NotFoundError(f"Song {song_id} does not exist")
    raise InvalidInputError(f"Song {song_id} is deleted or has its metadata blocked")


async def load_artist_songs(session: AsyncSession, artist_ids: list[int]) -> list[ArtistSong]:
    # The artists in the order written; the first one is the primary
    artists = await ArtistService(session).find_by_ids(artist_ids)
    artist_by_id = {}
    for artist in artists:
        artist_by_id[artist.id] = artist
    artist_songs = []
    for index, artist_id in enumerate(artist_ids):
        if artist_id not in artist_by_id:
            raise NotFoundError(f"Artist {artist_id} does not exist")
        artist_songs.append(ArtistSong(artist=artist_by_id[artist_id], is_primary=index == 0, sort=index))
    return artist_songs


async def load_album_songs(session: AsyncSession, album_id: int) -> list[AlbumSong]:
    albums = await AlbumService(session).find_by_ids([album_id])
    if not albums:
        raise NotFoundError(f"Album {album_id} does not exist")
    return [AlbumSong(album=albums[0], is_primary=True)]


async def build_written_song(session: AsyncSession, song: Song, title: str | None, artist_ids: list[int] | None,
                             artist: str | None, album_id: int | None, album: str | None) -> Song:
    # A temporary song, never added to the session, with what is written: an artist that exists goes as an artist, a
    # written name goes in the hint, as a guess. What is not written is none; the title is the song's when empty
    written_title = song.title
    if is_written(title):
        written_title = title.strip()
    artist_songs = []
    hint = SongHint()
    if artist_ids:
        artist_songs = await load_artist_songs(session, artist_ids)
    elif is_written(artist):
        hint.title = written_title
        hint.artists = [artist.strip()]
    album_songs = []
    if album_id is not None:
        album_songs = await load_album_songs(session, album_id)
    elif is_written(album):
        hint.album = album.strip()
    return Song(
        title=written_title,
        variant=song.variant,
        file=song.file,
        info_hint=hint.to_info_hint(),
        external_ids=[],
        artist_songs=artist_songs,
        album_songs=album_songs,
    )


async def find_song_candidates(session: AsyncSession, song_id: int, module_name: str | None, title: str | None,
                               artist_ids: list[int] | None, artist: str | None, album_id: int | None,
                               album: str | None) -> list[dict[str, Any]]:
    # One answer per module, in the order of the registry, all searched at once: its candidates, or its error. A module
    # that fails does not fail the others; the user chooses among what came
    modules = list_running_find_modules(module_name)
    song = await load_song_for_search(session, song_id)
    search_song = song
    if is_written(title) or artist_ids or is_written(artist) or album_id is not None or is_written(album):
        search_song = await build_written_song(session, song, title, artist_ids, artist, album_id, album)
    # Meta calls: no account. No transaction stays open while the internet answers; the objects keep their values
    calls = []
    call_builder = ModuleCallBuilder(session)
    for module in modules:
        calls.append(await call_builder.build_call(module, CallPurpose.META, None))
    await session.commit()
    searches = []
    for index, module in enumerate(modules):
        searches.append(search_module(module, search_song, calls[index]))
    return list(await asyncio.gather(*searches))


async def search_module(module: Module, song: Song, call: ModuleCall) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "module": module.name,
        "candidates": [],
        "error": None,
    }
    try:
        candidates = await module.find_song_candidates(song, call)
    except Exception as error:
        logger.warning("%s could not search song %s: %s", module.name, song.id, error)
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


async def pick_song_candidate(session: AsyncSession, song_id: int, module_name: str, provider: str,
                              key_type: str, external_id: str, user_id: int) -> None:
    module = find_running_find_module(module_name)
    if provider not in module.EXTERNAL_KEYS:
        raise InvalidInputError(f"{module.name} does not write {provider} ids")
    if key_type not in module.EXTERNAL_KEYS[provider]["key_types"]:
        raise InvalidInputError(f"{module.name} does not write {provider} ids of the type {key_type}")
    # Locked until the module saves, so the song is decided as it is now
    songs = await SongService(session).find_locked_by_ids([song_id])
    if not songs or songs[0].deleted_at is not None:
        raise NotFoundError(f"Song {song_id} does not exist")
    song = songs[0]
    if song.block_meta:
        raise InvalidInputError(f"Song {song_id} has its metadata blocked")
    call = await ModuleCallBuilder(session).build_call(module, CallPurpose.META, None)
    await module.pick_song_candidate(song, provider, key_type, external_id, call)
    # The lock of the song ends here, so the meta worker can take its own
    await session.commit()
    # Every running meta module, as after a download: each one decides what to do with the song
    await get_meta_worker().queue_songs([song_id], [], user_id)
