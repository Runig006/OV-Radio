from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.album import Album
from ov_radio.repositories.basic_repository import BasicRepository


class AlbumRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Album)

    def build_detail_query(self) -> Select:
        statement = select(Album)
        statement = statement.options(selectinload(Album.artist))
        statement = statement.options(selectinload(Album.external_ids))
        return statement
