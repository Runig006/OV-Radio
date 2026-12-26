from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.database.base import Entity
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService

from ..protocol.subsonic_call import BATCH_SIZE, SubsonicCall
from ..protocol.subsonic_error import ERROR_GENERIC, ERROR_NOT_FOUND, SubsonicError

# The most rows a list endpoint gives in one call, whatever the client asks
MAXIMUM_LIST_SIZE = 500


async def list_all_models(service: BasicCrudService, list_filter: dict[str, Any]) -> list[Entity]:
    # Every row of a list, read by cursor in batches
    models: list[Entity] = []
    cursor = None
    while True:
        page = {
            "cursor": cursor,
            "limit": BATCH_SIZE,
        }
        result = await service.list_models(list_filter, page)
        models.extend(result["items"])
        cursor = result["next_cursor"]
        if cursor is None:
            break
    return models


async def list_models_by_offset(
    service: BasicCrudService,
    list_filter: dict[str, Any],
    offset: int,
    size: int,
) -> list[Entity]:
    # One stretch of a list the way Subsonic asks for it: how many and how many to skip
    if size == 0:
        return []
    page = {
        "offset": offset,
        "limit": size,
    }
    result = await service.list_models(list_filter, page)
    return result["items"]


def read_list_size(call: SubsonicCall, name: str, default: int) -> int:
    size = call.get_int_param(name)
    if size is None:
        return default
    if size < 0 or size > MAXIMUM_LIST_SIZE:
        raise SubsonicError(ERROR_GENERIC, f"Parameter '{name}' must be from 0 to {MAXIMUM_LIST_SIZE}")
    return size


def read_list_offset(call: SubsonicCall, name: str) -> int:
    offset = call.get_int_param(name)
    if offset is None:
        return 0
    if offset < 0:
        raise SubsonicError(ERROR_GENERIC, f"Parameter '{name}' cannot be negative")
    return offset


async def find_genre_id(session: AsyncSession, genre_name: str) -> int:
    # The genre of a name as the clients send it; an unknown one is error 70
    folded_name = fold_for_search(genre_name)
    genre_service = GenreService(session)
    id_by_name = await genre_service.find_ids_by_unique_keys([folded_name])
    if folded_name not in id_by_name:
        raise SubsonicError(ERROR_NOT_FOUND, f"Genre {genre_name} not found")
    return id_by_name[folded_name]
