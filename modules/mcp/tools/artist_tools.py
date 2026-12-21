from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.services.crud.artist_service import ArtistService

from ..resources.library_resource import get_artist_resource, get_resources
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

ARTIST_LABEL = "Artists"
ARTIST_EDIT_KEYS = ("name",)


async def search_artists(
    search: str = "",
    cursor: str | None = None,
    limit: PageLimit = DEFAULT_LIMIT,
) -> dict[str, Any]:
    service = ArtistService(get_caller_session())
    list_filter = {
        "search": search,
    }
    page = {
        "cursor": cursor,
        "limit": limit,
    }
    result = await service.list_models(list_filter, page)
    resources = get_resources(result["items"], get_artist_resource)
    return build_page("artists", resources, result["next_cursor"], result["total"])


async def update_artists(artists: list[dict[str, Any]]) -> dict[str, Any]:
    require_library_manage()
    check_edit_items(artists, ARTIST_EDIT_KEYS, ARTIST_LABEL)
    service = ArtistService(get_caller_session())
    saved = await save_edited_items(service, artists, ARTIST_LABEL)
    return {
        "artists": get_resources(saved, get_artist_resource),
    }


async def merge_artists(into: int, ids: list[int]) -> dict[str, Any]:
    # Each artist of ids goes into the one of into: its songs, albums and external ids, and then it is gone
    require_library_manage()
    if into in ids:
        raise ToolError(f"Artist {into} cannot be merged into itself")
    service = ArtistService(get_caller_session())
    all_ids = [into]
    all_ids.extend(ids)
    await find_all_by_ids(service, all_ids, ARTIST_LABEL)
    for removed_id in ids:
        try:
            await service.merge_artists(into, removed_id)
        except (InvalidInputError, NotFoundError) as error:
            await service.session.rollback()
            raise ToolError(str(error)) from None
    kept = await find_all_by_ids(service, [into], ARTIST_LABEL)
    return {
        "artist": get_artist_resource(kept[0]),
    }


ARTIST_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_artists",
        "function": search_artists,
        "description": "Search artists by words of their name. Pages with cursor: pass the next_cursor of a page to "
                       "get the next one.",
    },
    {
        "name": "update_artists",
        "function": update_artists,
        "description": "Rename artists. Each item has the id and the new name. Needs a user that can manage the "
                       "library.",
    },
    {
        "name": "merge_artists",
        "function": merge_artists,
        "description": "Merge duplicated artists: every artist of ids goes into the artist of into, with its songs, "
                       "albums and external ids, and is then deleted. Needs a user that can manage the library.",
    },
]
