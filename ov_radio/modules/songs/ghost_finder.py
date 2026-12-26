import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.album import Album
from ov_radio.models.song import Song
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs import song_finder
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

# The ghosts of the library: the albums of an artist and the songs of an album that the modules that know discographies
# know and the library does not have. The modules are asked one after another, never at once, and each one answers on its
# own: one that fails answers its error, so the others still answer. Every call is of the user who looks, and nothing is
# saved: the user searches the ghost songs as any wanted song and downloads the ones chosen

logger = logging.getLogger(__name__)

# Songs of an album of the library read to know which ones it has, at most
ALBUM_SONGS_LIMIT = 500


def list_listers() -> list[Module]:
    # In the order of the registry, the one with more weight first
    modules = get_module_registry().get_running_modules_with(ModuleCapability.LIST_DISCOGRAPHY)
    if not modules:
        raise InvalidInputError("No running module knows discographies")
    return modules


# region Albums

async def list_ghost_albums(session: AsyncSession, artist_id: int, user_id: int) -> list[dict[str, Any]]:
    # One answer per module: {module, albums} with the albums of the artist the library does not have, or {module, error}
    listers = list_listers()
    if not await ArtistService(session).find_by_ids([artist_id]):
        raise NotFoundError(f"Artist {artist_id} does not exist")
    library_albums = await AlbumService(session).find_albums_by_artist_id(artist_id)
    answers = []
    for module in listers:
        answers.append(await list_module_ghost_albums(session, module, artist_id, library_albums, user_id))
    return answers


async def list_module_ghost_albums(session: AsyncSession, module: Module, artist_id: int, library_albums: list[Album],
                                   user_id: int) -> dict[str, Any]:
    # The context is read and its transaction ended before the internet is asked
    context = await ModuleContextBuilder(session).build_context(module, CallPurpose.PERSONAL, user_id, None)
    await session.commit()
    try:
        albums = await module.list_artist_albums(artist_id, context)
    except Exception as error:
        logger.warning("%s could not list the albums of artist %s: %s", module.name, artist_id, error)
        return {
            "module": module.name,
            "error": str(error),
        }
    ghosts = []
    for album in albums:
        if not is_library_album(album, library_albums):
            ghosts.append(album)
    return {
        "module": module.name,
        "albums": ghosts,
    }


def is_library_album(album: AlbumHint, library_albums: list[Album]) -> bool:
    for library_album in library_albums:
        if album.is_album(library_album):
            return True
    return False

# endregion


# region Songs

async def read_library_album(session: AsyncSession, album_id: int) -> Album:
    albums = await AlbumService(session).find_by_ids([album_id])
    if not albums:
        raise NotFoundError(f"Album {album_id} does not exist")
    return albums[0]


async def list_ghost_songs(session: AsyncSession, album: AlbumHint, album_id: int | None,
                           user_id: int) -> list[dict[str, Any]]:
    # One answer per module: {module, songs} with the songs of the album the library does not have, or {module, error}.
    # album_id is the album of the library the hint is of, None for one the library does not have: the songs of that album
    # are had by their title too, whatever their length
    listers = list_listers()
    album_titles = set()
    if album_id is not None:
        for song in await list_album_library_songs(session, album_id):
            album_titles.add((fold_for_search(song.title), song.variant))
    answers = []
    for module in listers:
        answers.append(await list_module_ghost_songs(session, module, album, album_titles, user_id))
    return answers


async def list_album_library_songs(session: AsyncSession, album_id: int) -> list[Song]:
    list_filter = {
        "filters": {
            "album_ids": [album_id],
            "file_statuses": list(song_finder.HERE_FILE_STATUSES),
        },
    }
    page = {
        "offset": 0,
        "limit": ALBUM_SONGS_LIMIT,
    }
    result = await SongService(session).list_models(list_filter, page)
    return result["items"]


async def list_module_ghost_songs(session: AsyncSession, module: Module, album: AlbumHint,
                                  album_titles: set[tuple[str, str | None]], user_id: int) -> dict[str, Any]:
    # The context is read and its transaction ended before the internet is asked
    context = await ModuleContextBuilder(session).build_context(module, CallPurpose.PERSONAL, user_id, None)
    await session.commit()
    try:
        songs = await module.list_album_songs(album, context)
    except Exception as error:
        logger.warning("%s could not list the songs of %s: %s", module.name, album.title, error)
        return {
            "module": module.name,
            "error": str(error),
        }
    ghosts = []
    for song in songs:
        if not song.title:
            continue
        if (fold_for_search(song.title), song.variant) in album_titles:
            continue
        if await is_library_song(session, song):
            continue
        ghosts.append(song)
    return {
        "module": module.name,
        "songs": ghosts,
    }


async def is_library_song(session: AsyncSession, wanted: SongHint) -> bool:
    # One external id of a song that is here is enough: the ones of a discography name one recording. Else the proofs of
    # the search of wanted songs
    song_service = SongService(session)
    counts = await song_finder.count_triples_by_song_id(song_service, wanted)
    if await song_finder.find_here_songs(song_service, list(counts)):
        return True
    return await song_finder.find_library_song(session, wanted) is not None

# endregion
