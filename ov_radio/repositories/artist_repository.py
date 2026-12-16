from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.artist import Artist
from ov_radio.repositories.basic_repository import BasicRepository


class ArtistRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Artist)

    async def find_artists_by_searchable_names(self, names: list[str]) -> list[Artist]:
        statement = select(Artist)
        statement = statement.where(Artist.name_searchable.in_(names))
        statement = statement.order_by(Artist.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_detail_query(self) -> Select:
        statement = select(Artist)
        statement = statement.options(selectinload(Artist.external_ids))
        return statement
