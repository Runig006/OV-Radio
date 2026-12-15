from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.base import Entity
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.repositories.artist_repository import ArtistRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class ArtistService(BasicCrudService):
    RELATION_KEYS = ("external_ids",)

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ArtistRepository(session))

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, ArtistExternalId, "artist_id")
