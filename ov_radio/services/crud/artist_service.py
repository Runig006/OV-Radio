from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.base import Entity
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.repositories.artist_repository import ArtistRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class ArtistService(BasicCrudService):
    RELATION_KEYS = ("external_ids",)
    WS_KIND = "artists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ArtistRepository(session))

    async def save(self, items: list[dict[str, Any]]) -> list[Entity]:
        # Items without id and with the same folded name are one artist: created once, the same model back for each
        unique_items = []
        position_by_name = {}
        positions = []
        for item in items:
            if "id" not in item:
                folded_name = fold_for_search(item["name"])
                if folded_name in position_by_name:
                    positions.append(position_by_name[folded_name])
                    continue
                position_by_name[folded_name] = len(unique_items)
            positions.append(len(unique_items))
            unique_items.append(item)
        unique_models = await super().save(unique_items)
        models = []
        for position in positions:
            models.append(unique_models[position])
        return models

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # An item without id whose folded name matches an existing artist updates that artist
        folded_names = []
        for item in items:
            if "id" not in item:
                folded_names.append(fold_for_search(item["name"]))
        existing_artists = await self.repository.find_artists_by_searchable_names(folded_names)
        id_by_name = {}
        for artist in existing_artists:
            id_by_name[artist.name_searchable] = artist.id
        for item in items:
            if "id" not in item:
                folded_name = fold_for_search(item["name"])
                if folded_name in id_by_name:
                    item["id"] = id_by_name[folded_name]

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, ArtistExternalId, "artist_id")
