from typing import Any

from ov_radio.casts.searchable import fold_for_search
from ov_radio.database.base import Entity
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.services.crud.basic_crud_service import BasicCrudService

# What makes an external id the same in a merge
EXTERNAL_ID_KEY = ("provider", "key_type", "external_id")


class MergeableCrudService(BasicCrudService):
    # The service of a table whose rows can be merged and looked for duplicates: songs, artists, albums and genres. Its
    # repository is a MergeableRepository

    # region Duplicates

    async def list_duplicates(self, page: dict[str, Any]) -> dict[str, Any]:
        # A page of the pairs that look like the same row, each with both rows: {items: [{first, second}], total}. The rows
        # of the page are read in one query
        result = await self.repository.list_duplicate_pairs(page)
        row_ids = []
        for first_id, second_id in result["pairs"]:
            row_ids.extend([first_id, second_id])
        row_by_id = {}
        if row_ids:
            for row in await self.repository.find_detailed_models_by_ids(sorted(set(row_ids))):
                row_by_id[row.id] = row
        items = []
        for first_id, second_id in result["pairs"]:
            if first_id in row_by_id and second_id in row_by_id:
                pair = {
                    "first": row_by_id[first_id],
                    "second": row_by_id[second_id],
                }
                items.append(pair)
        return {
            "items": items,
            "total": result["total"],
        }

    # endregion

    # region Merge

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every row of ids goes into the one of into_id in one transaction; each kind says what moves
        raise NotImplementedError

    # The column that names a row, the one its aliases are other values of
    NAME_COLUMN: str = "name"

    async def lock_merge_rows(self, into_id: int, ids: list[int]) -> tuple[Entity, list[Entity]]:
        # The row that stays and the ones that go, locked and read fresh, so the merge decides with the rows as they are
        # until the commit. Merging nothing or a row into itself is a 422, a row that does not exist a 404
        model_name = self.repository.model.__name__
        removed_ids = []
        for row_id in ids:
            if row_id == into_id:
                raise InvalidInputError(f"{model_name} {into_id} cannot be merged into itself")
            if row_id not in removed_ids:
                removed_ids.append(row_id)
        if not removed_ids:
            raise InvalidInputError(f"Nothing to merge into {model_name} {into_id}")

        rows = await self.find_locked_by_ids([into_id] + removed_ids)
        row_by_id = {}
        for row in rows:
            if self.is_mergeable(row):
                row_by_id[row.id] = row
        for row_id in [into_id] + removed_ids:
            if row_id not in row_by_id:
                raise NotFoundError(f"{model_name} {row_id} does not exist")
        removed = []
        for row_id in removed_ids:
            removed.append(row_by_id[row_id])
        return row_by_id[into_id], removed

    def is_mergeable(self, row: Entity) -> bool:
        return True

    def merge_aliases(self, into: Entity, removed: list[Entity]) -> None:
        # The names and aliases of the rows that go become aliases of the one that stays, once each, but its own name
        own_name = fold_for_search(getattr(into, self.NAME_COLUMN))
        aliases = []
        folded_aliases = set()
        candidates = list(into.aliases or [])
        for row in removed:
            candidates.append(getattr(row, self.NAME_COLUMN))
            candidates.extend(row.aliases or [])
        for candidate in candidates:
            folded_candidate = fold_for_search(candidate)
            if folded_candidate == "" or folded_candidate == own_name or folded_candidate in folded_aliases:
                continue
            folded_aliases.add(folded_candidate)
            aliases.append(candidate)
        if aliases != list(into.aliases or []):
            into.aliases = aliases

    # endregion
