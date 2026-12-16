from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import Song
from ov_radio.repositories.basic_repository import BasicRepository


class ArtistRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Artist)

    async def find_artists_by_searchable_names(self, names: list[str]) -> list[Artist]:
        statement = select(Artist)
        statement = statement.where(Artist.name_searchable.in_(names))
        statement = statement.order_by(Artist.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(ArtistSong.id))
        statement = statement.join(Song, Song.id == ArtistSong.song_id)
        statement = statement.where(ArtistSong.artist_id == Artist.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Artist)
        return statement.scalar_subquery()

    def build_detail_query(self) -> Select:
        statement = select(Artist)
        statement = statement.options(selectinload(Artist.external_ids))
        statement = statement.options(with_expression(Artist.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        return Artist.name_searchable.contains(word, autoescape=True)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Artist.name_searchable
        if name == "song_count":
            return self.build_song_count()
        return super().build_sort(name, filters)
