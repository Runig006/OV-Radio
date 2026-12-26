from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.repositories.basic_repository import BasicRepository
from ov_radio.services.ws.ws_hub import get_ws_hub


class BasicCrudService:
    # Keys of a saved item that are not columns; pre_save and post_save handle them
    RELATION_KEYS: tuple[str, ...] = ()

    # Kind of the WS messages that announce its rows to the front; None announces nothing
    WS_KIND: str | None = None

    def __init__(self, session: AsyncSession, repository: BasicRepository):
        self.session = session
        self.repository = repository

    async def find_by_ids(self, ids: list[int]) -> list[Entity]:
        return await self.repository.find_detailed_models_by_ids(ids)

    async def find_locked_by_ids(self, ids: list[int]) -> list[Entity]:
        # To decide with the rows as they are now and save in the same transaction; the lock lasts until the commit
        await lock_for_save(self.session, self.repository.model.__tablename__)
        return await self.repository.find_locked_detailed_models_by_ids(ids)

    async def list_models(self, list_filter: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
        # list_filter is {search, filters, sort, direction}; page is {cursor, limit}, {offset, limit} or {page,
        # per_page}. See BasicRepository.list_models
        return await self.repository.list_models(list_filter, page)

    async def save(self, items: list[dict[str, Any]]) -> list[Entity]:
        # An item with an id updates that row, one without an id creates a new one; same order back. The service does not
        # look for duplicates: only a table that declares a unique key (genres, by name) reuses rows, where items without
        # id that share the key are one row and a row that already has it comes back as it is. The lock of the table is
        # taken before looking, so two saves at once never both miss the row
        await lock_for_save(self.session, self.repository.model.__tablename__)
        unique_items, positions = self.merge_items_by_unique_key(items)
        await self.fill_existing_ids(unique_items)
        relations = self.split_relations(unique_items)
        await self.pre_save(unique_items, relations)
        unique_models = await self.fill_models(unique_items)
        await self.repository.add_models(unique_models)
        await self.post_save(unique_models, relations)
        await self.session.commit()
        self.announce_changes([model.id for model in unique_models], [])
        models = []
        for position in positions:
            models.append(unique_models[position])
        return models

    async def delete(self, ids: list[int]) -> None:
        await self.repository.delete_models_by_ids(ids)
        await self.session.commit()
        self.announce_changes([], ids)

    def announce_changes(self, saved_ids: list[int], deleted_ids: list[int]) -> None:
        # Always after the commit: the front reads the rows as soon as it knows
        if self.WS_KIND is None:
            return
        if not saved_ids and not deleted_ids:
            return
        get_ws_hub().publish_change(self.WS_KIND, saved_ids, deleted_ids)

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # What makes two new items the same row, e.g. the folded name of a genre; None keeps every item apart
        return None

    def read_new_name(self, item: dict[str, Any]) -> str:
        # A new row of a table of names is its name: without one there is no row to make
        name = item.get("name")
        if not isinstance(name, str) or name.strip() == "":
            raise InvalidInputError(f"A new {self.repository.model.__name__} needs a name")
        return name

    def check_new_names(self, items: list[dict[str, Any]]) -> None:
        for item in items:
            if "id" not in item:
                self.read_new_name(item)

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        # The rows that already have those keys
        return {}

    def merge_items_by_unique_key(self, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
        # The items without repeated keys, and for each given item its position among them
        unique_items = []
        positions = []
        position_by_key = {}
        for item in items:
            key = None
            if "id" not in item:
                key = self.build_unique_key(item)
            if key is not None and key in position_by_key:
                positions.append(position_by_key[key])
                continue
            if key is not None:
                position_by_key[key] = len(unique_items)
            positions.append(len(unique_items))
            unique_items.append(item)
        return unique_items, positions

    async def fill_existing_ids(self, items: list[dict[str, Any]]) -> None:
        # An item without id whose key is already in a row is that row, untouched
        keys = []
        for item in items:
            if "id" not in item:
                keys.append(self.build_unique_key(item))
        id_by_key = await self.find_ids_by_unique_keys(keys)
        for item in items:
            if "id" not in item:
                key = self.build_unique_key(item)
                if key in id_by_key:
                    self.keep_existing_row(item, id_by_key[key])

    def keep_existing_row(self, item: dict[str, Any], row_id: int) -> None:
        # The values of the item are dropped: the caller gets the row as it is and decides
        item.clear()
        item["id"] = row_id

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        pass

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        pass

    def split_relations(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        relations = []
        for item in items:
            item_relations = {}
            for key in self.RELATION_KEYS:
                if key in item:
                    item_relations[key] = item.pop(key)
            relations.append(item_relations)
        return relations

    async def fill_models(self, items: list[dict[str, Any]]) -> list[Entity]:
        ids = []
        for item in items:
            if "id" in item:
                ids.append(item["id"])
        existing_by_id = {}
        for model in await self.repository.find_models_by_ids(ids, for_update=True):
            existing_by_id[model.id] = model
        column_names = self.repository.get_column_names()
        models = []
        for item in items:
            if "id" in item:
                if item["id"] not in existing_by_id:
                    raise NotFoundError(f"{self.repository.model.__name__} {item['id']} does not exist")
                model = existing_by_id[item["id"]]
            else:
                model = self.repository.model()
            for key, value in item.items():
                if key == "id":
                    continue
                if key not in column_names:
                    raise InvalidInputError(f"{self.repository.model.__name__} has no field '{key}'")
                setattr(model, key, value)
            models.append(model)
        return models

    async def replace_children(
        self,
        children_by_owner: dict[int, list[dict[str, Any]]],
        child_model: type[Entity],
        owner_column: str,
    ) -> None:
        # Only the owners present in children_by_owner lose their old children and get the new ones
        owner_ids = list(children_by_owner.keys())
        if not owner_ids:
            return
        await self.repository.delete_children_of(child_model, owner_column, owner_ids)
        children = []
        for owner_id, owner_children in children_by_owner.items():
            for child_values in owner_children:
                child = child_model(**child_values)
                setattr(child, owner_column, owner_id)
                children.append(child)
        await self.repository.add_models(children)

    def collect_children(
        self,
        models: list[Entity],
        relations: list[dict[str, Any]],
        key: str,
    ) -> dict[int, list[dict[str, Any]]]:
        children_by_owner = {}
        for index, model in enumerate(models):
            if key in relations[index]:
                children_by_owner[model.id] = relations[index][key]
        return children_by_owner

    def collect_links(
        self,
        models: list[Entity],
        relations: list[dict[str, Any]],
        ids_key: str,
        id_column: str,
    ) -> dict[int, list[dict[str, Any]]]:
        # Pivot rows from a list of ids, in the given order: {owner_id: [{id_column: id, "sort": n}, ...]}
        links_by_owner = {}
        for index, model in enumerate(models):
            if ids_key not in relations[index]:
                continue
            links = []
            for sort, related_id in enumerate(relations[index][ids_key]):
                link = {
                    id_column: related_id,
                    "sort": sort,
                }
                links.append(link)
            links_by_owner[model.id] = links
        return links_by_owner
