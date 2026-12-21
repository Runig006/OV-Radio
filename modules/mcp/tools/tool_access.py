from typing import Annotated, Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import Entity
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService

from ..server.mcp_caller import get_caller_user

DEFAULT_LIMIT = 20
MAXIMUM_LIMIT = 100

# How many rows a search gives at most in one page
PageLimit = Annotated[int, Field(ge=1, le=MAXIMUM_LIMIT)]


def require_library_manage() -> None:
    if not get_caller_user().can(Permission.LIBRARY_MANAGE):
        raise ToolError("The user of this API key cannot edit the library")


def check_edit_items(items: list[dict[str, Any]], allowed_keys: tuple[str, ...], label: str) -> None:
    # Only rows that exist are edited here, and only the fields the tool offers
    for position, item in enumerate(items):
        if "id" not in item:
            raise ToolError(f"{label} {position} has no id")
        for key in item:
            if key != "id" and key not in allowed_keys:
                raise ToolError(f"{label} {item['id']}: '{key}' cannot be edited here")


def find_missing_ids(models: list[Entity], ids: list[int]) -> list[int]:
    found_ids = set()
    for model in models:
        found_ids.add(model.id)
    missing_ids = []
    for requested_id in ids:
        if requested_id not in found_ids:
            missing_ids.append(requested_id)
    return missing_ids


async def find_all_by_ids(service: BasicCrudService, ids: list[int], label: str) -> list[Entity]:
    # The rows in the order asked; a missing one is an error of the tool, so the model can see which
    models = await service.find_by_ids(ids)
    missing_ids = find_missing_ids(models, ids)
    if missing_ids:
        raise ToolError(f"{label} {missing_ids} do not exist")
    models_by_id = {}
    for model in models:
        models_by_id[model.id] = model
    ordered = []
    for requested_id in ids:
        ordered.append(models_by_id[requested_id])
    return ordered


async def save_edited_items(service: BasicCrudService, items: list[dict[str, Any]], label: str) -> list[Entity]:
    # Saved by the service as the front saves them, then read again with their relations to show them
    ids = []
    for item in items:
        ids.append(item["id"])
    try:
        await service.save(items)
    except (InvalidInputError, NotFoundError) as error:
        await service.session.rollback()
        raise ToolError(str(error)) from None
    return await find_all_by_ids(service, ids, label)


def build_page(key: str, items: list[dict[str, Any]], next_cursor: str | None, total: int) -> dict[str, Any]:
    return {
        key: items,
        "next_cursor": next_cursor,
        "total": total,
    }
