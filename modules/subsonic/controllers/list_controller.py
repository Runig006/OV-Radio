from typing import Any

from ov_radio.models.song import CATALOG_FILE_STATUSES
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService

from ..protocol.subsonic_call import SubsonicCall
from ..protocol.subsonic_error import ERROR_GENERIC, SubsonicError
from ..resources.subsonic_lists import (
    find_genre_id,
    list_all_models,
    list_models_by_offset,
    read_list_offset,
    read_list_size,
)
from ..resources.subsonic_resource import get_album_resource, get_artist_resource, get_song_resource

DEFAULT_LIST_SIZE = 10
DEFAULT_SEARCH_SIZE = 20

# The lists that need plays, ratings or stars, which OV-Radio does not keep: they answer empty
UNTRACKED_ALBUM_LIST_TYPES: tuple[str, ...] = ("frequent", "recent", "highest", "starred")


def build_playable_song_filters() -> dict[str, Any]:
    # The songs a player can play: the ones in the catalog; the lists already leave the deleted ones out
    return {
        "file_statuses": list(CATALOG_FILE_STATUSES),
    }


def build_playable_filters() -> dict[str, Any]:
    # Artists, albums and genres with at least one song a player can play
    return {
        "playable": True,
    }


# region Album lists

async def handle_get_album_list2(call: SubsonicCall) -> dict[str, Any]:
    list_type = call.get_required_param("type")
    size = read_list_size(call, "size", DEFAULT_LIST_SIZE)
    offset = read_list_offset(call, "offset")
    albums = []
    if list_type not in UNTRACKED_ALBUM_LIST_TYPES:
        list_filter = await build_album_list_filter(call, list_type)
        albums = await list_models_by_offset(AlbumService(call.session), list_filter, offset, size)
    resources = []
    for album in albums:
        resources.append(get_album_resource(album))
    return {
        "albumList2": {
            "album": resources,
        },
    }


async def build_album_list_filter(call: SubsonicCall, list_type: str) -> dict[str, Any]:
    filters = build_playable_filters()
    list_filter: dict[str, Any] = {
        "filters": filters,
    }
    match list_type:
        case "random":
            list_filter["sort"] = "random"
        case "newest":
            list_filter["sort"] = "created_at"
            list_filter["direction"] = "desc"
        case "alphabeticalByName":
            list_filter["sort"] = "name"
        case "alphabeticalByArtist":
            list_filter["sort"] = "artist"
        case "byYear":
            # A from after the to asks for the years backwards
            from_year = call.get_required_int_param("fromYear")
            to_year = call.get_required_int_param("toYear")
            filters["from_year"] = min(from_year, to_year)
            filters["to_year"] = max(from_year, to_year)
            list_filter["sort"] = "year"
            if from_year > to_year:
                list_filter["direction"] = "desc"
        case "byGenre":
            genre_id = await find_genre_id(call.session, call.get_required_param("genre"))
            filters["genre_ids"] = [genre_id]
            list_filter["sort"] = "name"
        case _:
            raise SubsonicError(ERROR_GENERIC, f"Unknown album list type: {list_type}")
    return list_filter

# endregion


# region Songs

async def handle_get_random_songs(call: SubsonicCall) -> dict[str, Any]:
    size = read_list_size(call, "size", DEFAULT_LIST_SIZE)
    filters = build_playable_song_filters()
    genre_name = call.get_optional_param("genre")
    if genre_name is not None:
        filters["genre_ids"] = [await find_genre_id(call.session, genre_name)]
    from_year = call.get_int_param("fromYear")
    if from_year is not None:
        filters["from_year"] = from_year
    to_year = call.get_int_param("toYear")
    if to_year is not None:
        filters["to_year"] = to_year
    list_filter = {
        "filters": filters,
        "sort": "random",
    }
    songs = await list_models_by_offset(SongService(call.session), list_filter, 0, size)
    return {
        "randomSongs": {
            "song": get_song_resources(songs),
        },
    }


async def handle_get_songs_by_genre(call: SubsonicCall) -> dict[str, Any]:
    genre_id = await find_genre_id(call.session, call.get_required_param("genre"))
    size = read_list_size(call, "count", DEFAULT_LIST_SIZE)
    offset = read_list_offset(call, "offset")
    filters = build_playable_song_filters()
    filters["genre_ids"] = [genre_id]
    list_filter = {
        "filters": filters,
        "sort": "title",
    }
    songs = await list_models_by_offset(SongService(call.session), list_filter, offset, size)
    return {
        "songsByGenre": {
            "song": get_song_resources(songs),
        },
    }


async def handle_get_top_songs(call: SubsonicCall) -> dict[str, Any]:
    # OV-Radio keeps no plays, so there is no ranking: it answers empty once the artist name is there
    call.get_required_param("artist")
    return {
        "topSongs": {},
    }


async def handle_get_similar_songs(call: SubsonicCall) -> dict[str, Any]:
    # OV-Radio keeps no similarity data: it answers empty once the id is there
    call.get_required_param("id")
    return {
        "similarSongs": {},
    }


def get_song_resources(songs: list[Any]) -> list[dict[str, Any]]:
    resources = []
    for song in songs:
        resources.append(get_song_resource(song))
    return resources

# endregion


# region Search

async def handle_search3(call: SubsonicCall) -> dict[str, Any]:
    return {
        "searchResult3": await search_library(call),
    }


async def handle_search2(call: SubsonicCall) -> dict[str, Any]:
    return {
        "searchResult2": await search_library(call),
    }


async def search_library(call: SubsonicCall) -> dict[str, Any]:
    # Artists, albums and songs that have the words of query, each list with its own count and offset. An empty
    # query gives everything: some clients read the whole library that way
    search = read_search_query(call.get_optional_param("query") or "")
    artist_filter = {
        "search": search,
        "filters": build_playable_filters(),
        "sort": "name",
    }
    album_filter = {
        "search": search,
        "filters": build_playable_filters(),
        "sort": "name",
    }
    song_filter = {
        "search": search,
        "filters": build_playable_song_filters(),
        "sort": "title",
    }
    artists = await list_models_by_offset(
        ArtistService(call.session),
        artist_filter,
        read_list_offset(call, "artistOffset"),
        read_list_size(call, "artistCount", DEFAULT_SEARCH_SIZE),
    )
    albums = await list_models_by_offset(
        AlbumService(call.session),
        album_filter,
        read_list_offset(call, "albumOffset"),
        read_list_size(call, "albumCount", DEFAULT_SEARCH_SIZE),
    )
    songs = await list_models_by_offset(
        SongService(call.session),
        song_filter,
        read_list_offset(call, "songOffset"),
        read_list_size(call, "songCount", DEFAULT_SEARCH_SIZE),
    )
    artist_resources = []
    for artist in artists:
        artist_resources.append(get_artist_resource(artist))
    album_resources = []
    for album in albums:
        album_resources.append(get_album_resource(album))
    return {
        "artist": artist_resources,
        "album": album_resources,
        "song": get_song_resources(songs),
    }


def read_search_query(query: str) -> str:
    # Clients send "" for everything, some with the quotes themselves
    return query.strip().strip('"')

# endregion


# region Genres

async def handle_get_genres(call: SubsonicCall) -> dict[str, Any]:
    # The genres with a song a player can play, with how many songs they have
    list_filter = {
        "filters": build_playable_filters(),
        "sort": "name",
    }
    genres = await list_all_models(GenreService(call.session), list_filter)
    resources = []
    for genre in genres:
        resource = {
            "value": genre.name,
            "songCount": genre.song_count,
        }
        resources.append(resource)
    return {
        "genres": {
            "genre": resources,
        },
    }

# endregion
