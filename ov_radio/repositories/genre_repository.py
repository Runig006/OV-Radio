from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.genre import Genre
from ov_radio.repositories.basic_repository import BasicRepository


class GenreRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Genre)

    def build_detail_query(self) -> Select:
        statement = select(Genre)
        statement = statement.options(selectinload(Genre.external_ids))
        return statement
