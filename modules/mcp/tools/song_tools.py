from typing import Any

from ov_radio.services.crud.song_service import SongService

from ..resources.library_resource import get_resources, get_song_resource
from ..server.mcp_caller import get_caller_session
from .tool_access import (
    DEFAULT_LIMIT,
    PageLimit,
    build_page,
    check_edit_items,
    find_all_by_ids,
    require_library_manage,
    save_edited_items,
)

SONG_LABEL = "Songs"

# artists: [{artist_id, is_primary}], one primary at most; albums: [{album_id, disc, track, is_primary}];
# genre_ids in order
SONG_EDIT_KEYS = ("title", "block_meta", "artists", "albums", "genre_ids")


async def search_songs(
    search: str = "",
    cursor: str | None = None,
    limit: PageLimit = DEFAULT_LIMIT,
) -> dict[str, Any]:
    service = SongService(get_caller_session())
    list_filter = {
        "search": search,
    }
    page = {
        "cursor": cursor,
        "limit": limit,
    }
    result = await service.list_models(list_filter, page)
    resources = get_resources(result["items"], get_song_resource)
    return build_page("songs", resources, result["next_cursor"], result["total"])


async def get_songs(ids: list[int]) -> dict[str, Any]:
    service = SongService(get_caller_session())
    songs = await find_all_by_ids(service, ids, SONG_LABEL)
    return {
        "songs": get_resources(songs, get_song_resource),
    }


async def update_songs(songs: list[dict[str, Any]]) -> dict[str, Any]:
    require_library_manage()
    check_edit_items(songs, SONG_EDIT_KEYS, SONG_LABEL)
    service = SongService(get_caller_session())
    saved = await save_edited_items(service, songs, SONG_LABEL)
    return {
        "songs": get_resources(saved, get_song_resource),
    }


SONG_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_songs",
        "function": search_songs,
        "description": "Search songs by words of their title, artists or album. Pages with cursor: pass the "
                       "next_cursor of a page to get the next one.",
    },
    {
        "name": "get_songs",
        "function": get_songs,
        "description": "Read songs by id, with their artists, albums and genres.",
    },
    {
        "name": "update_songs",
        "function": update_songs,
        "description": "Fix songs. Each item has the id and only the fields to change: title, block_meta (true keeps "
                       "the metadata modules out of the song), artists ([{artist_id, is_primary}], one primary at "
                       "most, the first when none, replaces the list), albums ([{album_id, disc, track, "
                       "is_primary}], same rule of the primary, replaces the list), genre_ids (in order, replaces "
                       "the list). Needs a user that can manage the library.",
    },
]
