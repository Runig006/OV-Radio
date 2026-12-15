from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.playlist import Playlist
from ov_radio.repositories.basic_repository import BasicRepository


class PlaylistRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Playlist)

    def build_detail_query(self) -> Select:
        statement = select(Playlist)
        statement = statement.options(selectinload(Playlist.playlist_songs))
        return statement
