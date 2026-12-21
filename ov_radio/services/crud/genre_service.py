from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.base import Entity
from ov_radio.models.genre_external_id import GenreExternalId
from ov_radio.repositories.genre_repository import GenreRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class GenreService(BasicCrudService):
    RELATION_KEYS = ("external_ids",)
    WS_KIND = "genres"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=GenreRepository(session))

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # One genre per folded name
        return fold_for_search(self.read_new_name(item))

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        genres = await self.repository.find_genres_by_searchable_names(keys)
        id_by_key = {}
        for genre in genres:
            id_by_key[genre.name_searchable] = genre.id
        return id_by_key

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, GenreExternalId, "genre_id")
