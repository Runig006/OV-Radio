from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.album import Album
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.song import Song
from ov_radio.repositories.basic_repository import BasicRepository


class AlbumRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Album)

    async def find_albums_by_searchable_names(self, names: list[str]) -> list[Album]:
        statement = select(Album)
        statement = statement.where(Album.name_searchable.in_(names))
        statement = statement.order_by(Album.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(AlbumSong.id))
        statement = statement.join(Song, Song.id == AlbumSong.song_id)
        statement = statement.where(AlbumSong.album_id == Album.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Album)
        return statement.scalar_subquery()

    def build_artist_name(self) -> ColumnElement[str]:
        statement = select(Artist.name_searchable)
        statement = statement.where(Artist.id == Album.artist_id)
        statement = statement.correlate(Album)
        return statement.scalar_subquery()

    def build_detail_query(self) -> Select:
        statement = select(Album)
        statement = statement.options(selectinload(Album.artist))
        statement = statement.options(selectinload(Album.external_ids))
        statement = statement.options(with_expression(Album.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        return Album.name_searchable.contains(word, autoescape=True)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "artist_id":
            return Album.artist_id == value
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Album.name_searchable
        if name == "song_count":
            return self.build_song_count()
        if name == "artist":
            return self.build_artist_name()
        if name == "year":
            return func.coalesce(Album.year, 0)
        if name == "created_at":
            return Album.created_at
        return super().build_sort(name, filters)
