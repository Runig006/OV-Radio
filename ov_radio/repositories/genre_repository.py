from typing import Any

from sqlalchemy import Select, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.genre import Genre
from ov_radio.models.genre_external_id import GenreExternalId
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.repositories.basic_repository import check_true_filter
from ov_radio.repositories.mergeable_repository import MergeableRepository


class GenreRepository(MergeableRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Genre)

    async def find_genres_by_searchable_names(self, names: list[str]) -> list[Genre]:
        statement = select(Genre)
        statement = statement.where(Genre.name_searchable.in_(names))
        statement = statement.order_by(Genre.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(GenreSong.id))
        statement = statement.join(Song, Song.id == GenreSong.song_id)
        statement = statement.where(GenreSong.genre_id == Genre.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Genre)
        return statement.scalar_subquery()

    def build_playable_condition(self) -> ColumnElement[bool]:
        # The genre has a song whose file is in place and that the user did not delete
        statement = select(GenreSong.id)
        statement = statement.join(Song, Song.id == GenreSong.song_id)
        statement = statement.where(GenreSong.genre_id == Genre.id, Song.file_status.in_(CATALOG_FILE_STATUSES))
        statement = statement.where(Song.deleted_at.is_(None))
        statement = statement.correlate(Genre)
        return statement.exists()

    def build_has_external_id_condition(self) -> ColumnElement[bool]:
        statement = select(GenreExternalId.id)
        statement = statement.where(GenreExternalId.genre_id == Genre.id)
        statement = statement.correlate(Genre)
        return statement.exists()

    def build_detail_query(self) -> Select:
        statement = select(Genre)
        statement = statement.options(selectinload(Genre.external_ids))
        statement = statement.options(with_expression(Genre.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        # The word in the name or in one of the aliases
        name_condition = Genre.name_searchable.contains(word, autoescape=True)
        return or_(name_condition, Genre.aliases_searchable.contains(word, autoescape=True))

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "playable":
            check_true_filter(name, value)
            return self.build_playable_condition()
        if name == "without_external_id":
            check_true_filter(name, value)
            return not_(self.build_has_external_id_condition())
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Genre.name_searchable
        if name == "song_count":
            return self.build_song_count()
        return super().build_sort(name, filters)
