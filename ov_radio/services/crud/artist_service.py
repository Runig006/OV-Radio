from collections.abc import Hashable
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

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # One artist per folded name
        return fold_for_search(item["name"])

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        artists = await self.repository.find_artists_by_searchable_names(keys)
        id_by_key = {}
        for artist in artists:
            id_by_key[artist.name_searchable] = artist.id
        return id_by_key

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, ArtistExternalId, "artist_id")
