from typing import Any

from sqlalchemy import Select, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.artist import Artist
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.repositories.basic_repository import check_count_filter, check_list_filter, check_true_filter
from ov_radio.repositories.mergeable_repository import MergeableRepository


class ArtistRepository(MergeableRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Artist)

    async def find_artists_by_searchable_names(self, names: list[str]) -> list[Artist]:
        # The artists of those folded names, with the relations of their detail loaded, the oldest first
        statement = self.build_detail_query()
        statement = statement.where(Artist.name_searchable.in_(names))
        statement = statement.order_by(Artist.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_artists_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Artist]:
        # The artists that have an external id of the provider and key_type in the list, with the relations of their
        # detail loaded, the oldest first
        id_statement = select(ArtistExternalId.artist_id).where(
            ArtistExternalId.provider == provider,
            ArtistExternalId.key_type == key_type,
            ArtistExternalId.external_id.in_(external_ids),
        )
        statement = self.build_detail_query()
        statement = statement.where(Artist.id.in_(id_statement))
        statement = statement.order_by(Artist.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(ArtistSong.id))
        statement = statement.join(Song, Song.id == ArtistSong.song_id)
        statement = statement.where(ArtistSong.artist_id == Artist.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Artist)
        return statement.scalar_subquery()

    def build_playable_condition(self) -> ColumnElement[bool]:
        # The artist has a song whose file is in place and that the user did not delete
        statement = select(ArtistSong.id)
        statement = statement.join(Song, Song.id == ArtistSong.song_id)
        statement = statement.where(ArtistSong.artist_id == Artist.id, Song.file_status.in_(CATALOG_FILE_STATUSES))
        statement = statement.where(Song.deleted_at.is_(None))
        statement = statement.correlate(Artist)
        return statement.exists()

    def build_genre_ids_condition(self, genre_ids: list[Any]) -> ColumnElement[bool]:
        # The artist has a song of one of the genres
        statement = select(ArtistSong.id)
        statement = statement.join(GenreSong, GenreSong.song_id == ArtistSong.song_id)
        statement = statement.where(ArtistSong.artist_id == Artist.id, GenreSong.genre_id.in_(genre_ids))
        statement = statement.correlate(Artist)
        return statement.exists()

    def build_has_external_id_condition(self) -> ColumnElement[bool]:
        statement = select(ArtistExternalId.id)
        statement = statement.where(ArtistExternalId.artist_id == Artist.id)
        statement = statement.correlate(Artist)
        return statement.exists()

    def build_detail_query(self) -> Select:
        statement = select(Artist)
        statement = statement.options(selectinload(Artist.external_ids))
        statement = statement.options(with_expression(Artist.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        # The word in the name or in one of the aliases
        name_condition = Artist.name_searchable.contains(word, autoescape=True)
        return or_(name_condition, Artist.aliases_searchable.contains(word, autoescape=True))

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "playable":
            check_true_filter(name, value)
            return self.build_playable_condition()
        if name == "genre_ids":
            return self.build_genre_ids_condition(check_list_filter(name, value))
        if name == "without_image":
            check_true_filter(name, value)
            return Artist.image.is_(None)
        if name == "without_external_id":
            check_true_filter(name, value)
            return not_(self.build_has_external_id_condition())
        if name == "min_song_count":
            return self.build_song_count() >= check_count_filter(name, value)
        if name == "max_song_count":
            return self.build_song_count() <= check_count_filter(name, value)
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Artist.name_searchable
        if name == "song_count":
            return self.build_song_count()
        return super().build_sort(name, filters)
