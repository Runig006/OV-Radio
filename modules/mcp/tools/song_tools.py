from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

import ov_radio.modules.songs.song_candidates as song_candidates
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.services.crud.song_service import SongService

from ..resources.library_resource import get_resources, get_song_resource
from ..server.mcp_caller import get_caller_session, get_caller_user
from .tool_access import (
    DEFAULT_LIMIT,
    PageLimit,
    build_page,
    check_edit_items,
    find_all_by_ids,
    require_library_edit,
    save_edited_items,
)

SONG_LABEL = "Songs"

# artists: [{artist_id, is_primary}], one primary at most; albums: [{album_id, disc, track, is_primary}];
# genre_ids in order; variant is null for the original, else nightcore, daycore, sped_up or slowed
SONG_EDIT_KEYS = ("title", "block_meta", "variant", "artists", "albums", "genre_ids")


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
    require_library_edit()
    check_edit_items(songs, SONG_EDIT_KEYS, SONG_LABEL)
    service = SongService(get_caller_session())
    saved = await save_edited_items(service, songs, SONG_LABEL)
    return {
        "songs": get_resources(saved, get_song_resource),
    }


async def find_song_candidates(
    id: int,
    module: str | None = None,
    title: str | None = None,
    artist_ids: list[int] | None = None,
    artist: str | None = None,
    album_id: int | None = None,
    album: str | None = None,
) -> list[dict[str, Any]]:
    require_library_edit()
    session = get_caller_session()
    try:
        return await song_candidates.find_song_candidates(session, id, module, title, artist_ids, artist, album_id,
                                                          album)
    except (InvalidInputError, NotFoundError) as error:
        await session.rollback()
        raise ToolError(str(error)) from None


async def pick_song_candidate(id: int, module: str, candidate: dict[str, Any]) -> dict[str, Any]:
    require_library_edit()
    session = get_caller_session()
    try:
        picked = SongCandidate.from_dict(candidate)
    except KeyError as error:
        raise ToolError(f"The candidate has no {error}") from None
    try:
        await song_candidates.pick_song_candidate(session, id, module, picked, get_caller_user().id)
    except (InvalidInputError, NotFoundError) as error:
        await session.rollback()
        raise ToolError(str(error)) from None
    return {
        "queued": 1,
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
                       "the metadata modules out of the song), variant (null for the original song, else nightcore, "
                       "daycore, sped_up or slowed; the title is then the one of the original, without the mark), artists ([{artist_id, is_primary}], one primary at "
                       "most, the first when none, replaces the list), albums ([{album_id, disc, track, "
                       "is_primary}], same rule of the primary, replaces the list), genre_ids (in order, replaces "
                       "the list). Needs a user that can manage the library.",
    },
    {
        "name": "find_song_candidates",
        "function": find_song_candidates,
        "description": "Search one song by hand in the modules that find songs, when its automatic search was not sure or "
                       "took the wrong one. The search is the automatic one, built from what is written: title (empty "
                       "is the title of the song), artist_ids (existing artists, in order, the first is primary), "
                       "artist (a name written, a guess), album_id (an existing album), album (a name written, a guess). "
                       "Nothing written searches as the automatic search does; an artist or album left out is none. "
                       "module is the name of one module, every running one when empty. Answers one entry per module, "
                       "the one with more weight first: module, error (the text of its failure, null when it searched; "
                       "a module that fails does not fail the others) and candidates: the match of the automatic search "
                       "first when there is one, then the rest, at most 25; each has provider, key_type, external_id, "
                       "url, title, artists, album, year, duration in seconds and note. Saves nothing. Needs a user that can manage the library.",
    },
    {
        "name": "pick_song_candidate",
        "function": pick_song_candidate,
        "description": "Choose one candidate of find_song_candidates for the song: pass the module and the candidate as "
                       "it came. The module writes it into the song and the metadata modules do the song again from it. "
                       "Needs a user that can manage the library.",
    },
]
