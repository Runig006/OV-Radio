from typing import Any

from ov_radio.services.crud.album_service import AlbumService

from ..resources.library_resource import get_album_resource, get_resources
from ..server.mcp_caller import get_caller_session
from .tool_access import (
    DEFAULT_LIMIT,
    PageLimit,
    build_page,
    check_edit_items,
    require_library_manage,
    save_edited_items,
)

ALBUM_LABEL = "Albums"

# artist_ids: ids only, in credit order; none is various artists
ALBUM_EDIT_KEYS = ("name", "year", "artist_ids")


async def search_albums(
    search: str = "",
    cursor: str | None = None,
    limit: PageLimit = DEFAULT_LIMIT,
) -> dict[str, Any]:
    service = AlbumService(get_caller_session())
    list_filter = {
        "search": search,
    }
    page = {
        "cursor": cursor,
        "limit": limit,
    }
    result = await service.list_models(list_filter, page)
    resources = get_resources(result["items"], get_album_resource)
    return build_page("albums", resources, result["next_cursor"], result["total"])


async def update_albums(albums: list[dict[str, Any]]) -> dict[str, Any]:
    require_library_manage()
    check_edit_items(albums, ALBUM_EDIT_KEYS, ALBUM_LABEL)
    service = AlbumService(get_caller_session())
    saved = await save_edited_items(service, albums, ALBUM_LABEL)
    return {
        "albums": get_resources(saved, get_album_resource),
    }


ALBUM_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_albums",
        "function": search_albums,
        "description": "Search albums by words of their name. Pages with cursor: pass the next_cursor of a page to "
                       "get the next one.",
    },
    {
        "name": "update_albums",
        "function": update_albums,
        "description": "Fix albums. Each item has the id and only the fields to change: name, year, artist_ids (in "
                       "credit order, replaces the list; empty is various artists). Needs a user that can manage the "
                       "library.",
    },
]
