from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.genre import Genre
from ov_radio.models.song import Song
from ov_radio.repositories.not_duplicate_repository import NotDuplicateRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService

# The tables whose rows can be said not to be the same, by the kind of the pair
KIND_MODELS: dict[str, type[Entity]] = {
    "songs": Song,
    "artists": Artist,
    "albums": Album,
    "genres": Genre,
}

# Ids read in one query
BATCH_SIZE = 500


def read_row_id(item: dict[str, Any], key: str) -> int:
    value = item.get(key)
    if type(value) is not int:
        raise InvalidInputError(f"A pair needs '{key}', the id of a row")
    return value


class NotDuplicateService(BasicCrudService):
    # The pairs of rows the user said are not the same, which the duplicate finder leaves out. A pair is never changed,
    # only made or deleted; the same two rows, in any order, are one pair

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=NotDuplicateRepository(session))

    async def save(self, items: list[dict[str, Any]]) -> list[Entity]:
        # Each item is {kind, first_id, second_id}; the lower id goes first. A pair there is already comes back as it is
        for item in items:
            self.check_pair(item)
        await self.check_rows_exist(items)
        return await super().save(items)

    def check_pair(self, item: dict[str, Any]) -> None:
        if "id" in item:
            raise InvalidInputError("A pair is not changed: delete it and make another")
        if item.get("kind") not in KIND_MODELS:
            raise InvalidInputError(f"The kind of a pair is one of {', '.join(KIND_MODELS)}")
        first_id = read_row_id(item, "first_id")
        second_id = read_row_id(item, "second_id")
        if first_id == second_id:
            raise InvalidInputError("A row is always the same as itself")
        item["first_id"] = min(first_id, second_id)
        item["second_id"] = max(first_id, second_id)

    async def check_rows_exist(self, items: list[dict[str, Any]]) -> None:
        # Both rows of every pair, read kind by kind and batch by batch
        ids_by_kind: dict[str, set[int]] = {}
        for item in items:
            row_ids = ids_by_kind.setdefault(item["kind"], set())
            row_ids.add(item["first_id"])
            row_ids.add(item["second_id"])
        for kind, row_ids in ids_by_kind.items():
            wanted = sorted(row_ids)
            found: set[int] = set()
            for start in range(0, len(wanted), BATCH_SIZE):
                batch = wanted[start:start + BATCH_SIZE]
                found.update(await self.repository.find_existing_ids(KIND_MODELS[kind], batch))
            missing = [row_id for row_id in wanted if row_id not in found]
            if missing:
                raise NotFoundError(f"{kind} {missing} do not exist")

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        return (item["kind"], item["first_id"], item["second_id"])

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        # The pairs there are already, kind by kind and batch by batch
        keys_by_kind: dict[str, list[tuple[str, int, int]]] = {}
        for key in keys:
            keys_by_kind.setdefault(key[0], []).append(key)
        id_by_key: dict[Hashable, int] = {}
        for kind, kind_keys in keys_by_kind.items():
            wanted = set(kind_keys)
            for start in range(0, len(kind_keys), BATCH_SIZE):
                batch = kind_keys[start:start + BATCH_SIZE]
                first_ids = sorted({key[1] for key in batch})
                second_ids = sorted({key[2] for key in batch})
                for pair in await self.repository.find_pairs(kind, first_ids, second_ids):
                    key = (pair.kind, pair.first_id, pair.second_id)
                    if key in wanted:
                        id_by_key[key] = pair.id
        return id_by_key
