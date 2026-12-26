from typing import Any

from sqlalchemy import Select, and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.repositories.basic_repository import (
    check_list_filter,
    check_true_filter,
    check_year_filter,
)
from ov_radio.repositories.mergeable_repository import MergeableRepository


class AlbumRepository(MergeableRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Album)

    async def find_albums_by_searchable_names(self, names: list[str]) -> list[Album]:
        # The albums of those folded names, with the relations of their detail loaded, the oldest first
        statement = self.build_detail_query()
        statement = statement.where(Album.name_searchable.in_(names))
        statement = statement.order_by(Album.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_albums_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Album]:
        # The albums that have an external id of the provider and key_type in the list, with the relations of their
        # detail loaded, the oldest first
        id_statement = select(AlbumExternalId.album_id).where(
            AlbumExternalId.provider == provider,
            AlbumExternalId.key_type == key_type,
            AlbumExternalId.external_id.in_(external_ids),
        )
        statement = self.build_detail_query()
        statement = statement.where(Album.id.in_(id_statement))
        statement = statement.order_by(Album.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_albums_by_artist_id(self, artist_id: int) -> list[Album]:
        # The albums the artist is credited on, with the relations of their detail loaded, the oldest first
        statement = self.build_detail_query()
        statement = statement.where(self.build_artist_id_condition(artist_id))
        statement = statement.order_by(Album.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(AlbumSong.id))
        statement = statement.join(Song, Song.id == AlbumSong.song_id)
        statement = statement.where(AlbumSong.album_id == Album.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Album)
        return statement.scalar_subquery()

    def build_first_artist_name(self) -> ColumnElement[Any]:
        # The name of the first artist of the album, by the sort of the artist links
        statement = select(Artist.name_searchable)
        statement = statement.join(AlbumArtist, AlbumArtist.artist_id == Artist.id)
        statement = statement.where(AlbumArtist.album_id == Album.id)
        statement = statement.order_by(AlbumArtist.sort, AlbumArtist.id)
        statement = statement.limit(1)
        statement = statement.correlate(Album)
        return statement.scalar_subquery()

    def build_artist_id_condition(self, artist_id: Any) -> ColumnElement[bool]:
        statement = select(AlbumArtist.id)
        statement = statement.where(AlbumArtist.album_id == Album.id, AlbumArtist.artist_id == artist_id)
        statement = statement.correlate(Album)
        return statement.exists()

    def build_artist_ids_condition(self, artist_ids: list[Any]) -> ColumnElement[bool]:
        # One of the artists is credited on the album
        statement = select(AlbumArtist.id)
        statement = statement.where(AlbumArtist.album_id == Album.id, AlbumArtist.artist_id.in_(artist_ids))
        statement = statement.correlate(Album)
        return statement.exists()

    def build_has_external_id_condition(self) -> ColumnElement[bool]:
        statement = select(AlbumExternalId.id)
        statement = statement.where(AlbumExternalId.album_id == Album.id)
        statement = statement.correlate(Album)
        return statement.exists()

    def build_genre_ids_condition(self, genre_ids: list[Any]) -> ColumnElement[bool]:
        # The album has a song of one of the genres
        statement = select(AlbumSong.id)
        statement = statement.join(GenreSong, GenreSong.song_id == AlbumSong.song_id)
        statement = statement.where(AlbumSong.album_id == Album.id, GenreSong.genre_id.in_(genre_ids))
        statement = statement.correlate(Album)
        return statement.exists()

    def build_playable_condition(self) -> ColumnElement[bool]:
        # The album has a song whose file is in place and that the user did not delete
        statement = select(AlbumSong.id)
        statement = statement.join(Song, Song.id == AlbumSong.song_id)
        statement = statement.where(AlbumSong.album_id == Album.id, Song.file_status.in_(CATALOG_FILE_STATUSES))
        statement = statement.where(Song.deleted_at.is_(None))
        statement = statement.correlate(Album)
        return statement.exists()

    def build_duplicate_conditions(self, first: Any, second: Any) -> list[ColumnElement[bool]]:
        # Two albums of the same name are a pair when they share an artist, or neither has one (various artists)
        first_link = aliased(AlbumArtist)
        second_link = aliased(AlbumArtist)
        shared_artist = select(first_link.id)
        shared_artist = shared_artist.join(second_link, second_link.artist_id == first_link.artist_id)
        shared_artist = shared_artist.where(first_link.album_id == first.id, second_link.album_id == second.id)
        first_artists = select(AlbumArtist.id).where(AlbumArtist.album_id == first.id)
        second_artists = select(AlbumArtist.id).where(AlbumArtist.album_id == second.id)
        without_artists = and_(~first_artists.exists(), ~second_artists.exists())
        return [or_(shared_artist.exists(), without_artists)]

    def build_detail_query(self) -> Select:
        statement = select(Album)
        statement = statement.options(selectinload(Album.album_artists).selectinload(AlbumArtist.artist))
        statement = statement.options(selectinload(Album.external_ids))
        statement = statement.options(with_expression(Album.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        # The word in the name or in one of the aliases
        name_condition = Album.name_searchable.contains(word, autoescape=True)
        return or_(name_condition, Album.aliases_searchable.contains(word, autoescape=True))

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "artist_id":
            return self.build_artist_id_condition(value)
        if name == "artist_ids":
            return self.build_artist_ids_condition(check_list_filter(name, value))
        if name == "genre_ids":
            return self.build_genre_ids_condition(check_list_filter(name, value))
        if name == "from_year":
            return Album.year >= check_year_filter(name, value)
        if name == "to_year":
            return Album.year <= check_year_filter(name, value)
        if name == "playable":
            check_true_filter(name, value)
            return self.build_playable_condition()
        if name == "without_cover":
            check_true_filter(name, value)
            return Album.cover.is_(None)
        if name == "without_external_id":
            check_true_filter(name, value)
            return not_(self.build_has_external_id_condition())
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Album.name_searchable
        if name == "song_count":
            return self.build_song_count()
        if name == "artist":
            # Albums without artists sort as ""; the cursor cannot take nulls
            return func.coalesce(self.build_first_artist_name(), "")
        if name == "year":
            return func.coalesce(Album.year, 0)
        if name == "created_at":
            return Album.created_at
        return super().build_sort(name, filters)
