from datetime import timedelta
from typing import Any

from sqlalchemy import Select, and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.database.base import utc_now
from ov_radio.database.searchable_aliases import ALIAS_SEPARATOR
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.radio_song import RadioSong
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.basic_repository import (
    check_count_filter,
    check_list_filter,
    check_true_filter,
    check_year_filter,
)
from ov_radio.repositories.mergeable_repository import MergeableRepository


class SongRepository(MergeableRepository):
    DEFAULT_SORT: str = "title"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Song)

    async def find_id_by_external_id(self, provider: str, key_type: str, external_id: str) -> int | None:
        # The song that has the external id, if any (provider, key_type and external_id are unique together)
        statement = select(SongExternalId.song_id).where(
            SongExternalId.provider == provider,
            SongExternalId.key_type == key_type,
            SongExternalId.external_id == external_id,
        )
        return await self.session.scalar(statement)

    async def find_songs_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Song]:
        # Songs that have an external id of the provider and key_type in the list, with the relations of their detail loaded
        id_statement = select(SongExternalId.song_id).where(
            SongExternalId.provider == provider,
            SongExternalId.key_type == key_type,
            SongExternalId.external_id.in_(external_ids),
        )
        statement = self.build_detail_query()
        statement = statement.where(Song.id.in_(id_statement))
        statement = statement.order_by(Song.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_songs_by_title_and_artist(self, title_searchable: str, artist_searchable: str,
                                             variant: str | None) -> list[Song]:
        # Songs not deleted that have the title (or have it as an alias), the variant, and a primary artist with the
        # name (or with it as an alias); both already folded for search. The relations of their detail are loaded
        title_alias = ALIAS_SEPARATOR + title_searchable + ALIAS_SEPARATOR
        artist_alias = ALIAS_SEPARATOR + artist_searchable + ALIAS_SEPARATOR
        artist_statement = select(ArtistSong.id)
        artist_statement = artist_statement.join(Artist, Artist.id == ArtistSong.artist_id)
        artist_statement = artist_statement.where(
            ArtistSong.song_id == Song.id,
            ArtistSong.is_primary.is_(True),
            or_(
                Artist.name_searchable == artist_searchable,
                Artist.aliases_searchable.contains(artist_alias, autoescape=True),
            ),
        )
        artist_statement = artist_statement.correlate(Song)
        statement = self.build_detail_query()
        statement = statement.where(Song.deleted_at.is_(None))
        statement = statement.where(
            or_(
                Song.title_searchable == title_searchable,
                Song.aliases_searchable.contains(title_alias, autoescape=True),
            ),
        )
        statement = statement.where(Song.variant.is_not_distinct_from(variant))
        statement = statement.where(artist_statement.exists())
        statement = statement.order_by(Song.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_random_ids_with_artists_of(self, song_ids: list[int], limit: int) -> list[int]:
        # Random playable songs that share an artist with any of those, without them
        shared_statement = select(ArtistSong.artist_id).where(ArtistSong.song_id.in_(song_ids))
        related_statement = select(ArtistSong.song_id).where(ArtistSong.artist_id.in_(shared_statement))
        return await self.find_random_playable_ids(related_statement, song_ids, limit)

    async def find_random_ids_with_genres_of(self, song_ids: list[int], excluded_ids: list[int], limit: int) -> list[int]:
        # Random playable songs that share a genre with any of those, without the excluded ones
        shared_statement = select(GenreSong.genre_id).where(GenreSong.song_id.in_(song_ids))
        related_statement = select(GenreSong.song_id).where(GenreSong.genre_id.in_(shared_statement))
        return await self.find_random_playable_ids(related_statement, excluded_ids, limit)

    async def find_random_playable_ids(self, related_statement: Select, excluded_ids: list[int], limit: int) -> list[int]:
        statement = select(Song.id)
        statement = statement.where(
            Song.id.in_(related_statement),
            Song.id.not_in(excluded_ids),
            Song.deleted_at.is_(None),
            Song.file_status.in_(CATALOG_FILE_STATUSES),
        )
        statement = statement.order_by(func.random())
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_meta_detailed_models_by_ids(self, ids: list[int]) -> list[Song]:
        statement = self.build_detail_query()
        statement = statement.where(Song.id.in_(ids))
        statement = statement.where(Song.deleted_at.is_(None))
        statement = statement.where(Song.block_meta.is_(False))
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_external_id_rows(self, provider: str, key_type: str, external_ids: list[str]) -> list[SongExternalId]:
        statement = select(SongExternalId)
        statement = statement.where(SongExternalId.provider == provider)
        statement = statement.where(SongExternalId.key_type == key_type)
        statement = statement.where(SongExternalId.external_id.in_(external_ids))
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_song_ids_by_md5(self, md5: str) -> list[int]:
        statement = select(Song.id)
        statement = statement.where(Song.md5 == md5)
        statement = statement.order_by(Song.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_song_ids_by_file_status(self, file_status: int) -> list[int]:
        statement = select(Song.id)
        statement = statement.where(Song.file_status == file_status)
        statement = statement.order_by(Song.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_playlist_ids_by_song_ids(self, song_ids: list[int]) -> list[int]:
        statement = select(PlaylistSong.playlist_id)
        statement = statement.where(PlaylistSong.song_id.in_(song_ids))
        statement = statement.distinct()
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_playlist_song_ids(self, song_ids: list[int]) -> set[int]:
        statement = select(PlaylistSong.song_id)
        statement = statement.where(PlaylistSong.song_id.in_(song_ids))
        statement = statement.distinct()
        result = await self.session.scalars(statement)
        return set(result.all())

    async def find_radio_ids_by_song_ids(self, song_ids: list[int]) -> list[int]:
        statement = select(RadioSong.radio_id)
        statement = statement.where(RadioSong.song_id.in_(song_ids))
        statement = statement.distinct()
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_group_song_ids(self, kind: str, group_id: int) -> list[int]:
        # The songs of an artist, an album or a genre that are not deleted: an album in its tracklist, an artist or a genre
        # album by album from the oldest year, the songs without album at the end
        statement = select(Song.id)
        statement = statement.where(Song.deleted_at.is_(None))
        match kind:
            case "artists":
                statement = statement.where(self.build_artist_ids_condition([group_id]))
                statement = statement.order_by(*self.build_discography_order())
            case "albums":
                statement = statement.where(self.build_album_ids_condition([group_id]))
                statement = statement.order_by(self.build_track_position(group_id), Song.title_searchable)
            case "genres":
                statement = statement.where(self.build_genre_ids_condition([group_id]))
                statement = statement.order_by(*self.build_discography_order())
            case _:
                raise InvalidInputError(f"'{kind}' is not a kind of group")
        statement = statement.order_by(Song.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    # Songs are duplicates by their title
    DUPLICATE_COLUMN = "title_searchable"

    def build_duplicate_conditions(self, first: Any, second: Any) -> list[ColumnElement[bool]]:
        # Two songs of the same title are a pair when neither is deleted, they have the same variant and the same primary
        # artist, or neither has one
        first_link = aliased(ArtistSong)
        second_link = aliased(ArtistSong)
        shared_artist = select(first_link.id)
        shared_artist = shared_artist.join(second_link, second_link.artist_id == first_link.artist_id)
        shared_artist = shared_artist.where(
            first_link.song_id == first.id,
            first_link.is_primary.is_(True),
            second_link.song_id == second.id,
            second_link.is_primary.is_(True),
        )
        first_artists = select(ArtistSong.id).where(ArtistSong.song_id == first.id)
        second_artists = select(ArtistSong.id).where(ArtistSong.song_id == second.id)
        without_artists = and_(~first_artists.exists(), ~second_artists.exists())
        return [
            first.deleted_at.is_(None),
            second.deleted_at.is_(None),
            first.variant.is_not_distinct_from(second.variant),
            or_(shared_artist.exists(), without_artists),
        ]

    def build_visible_conditions(self, filters: dict[str, Any]) -> list[ColumnElement[bool]]:
        # Deleted songs leave the lists, unless the list is the trash: then only they are in it
        if "deleted" in filters:
            check_true_filter("deleted", filters["deleted"])
            return [Song.deleted_at.is_not(None)]
        return [Song.deleted_at.is_(None)]

    def build_detail_query(self) -> Select:
        statement = select(Song)
        statement = statement.options(selectinload(Song.album_songs).selectinload(AlbumSong.album).selectinload(Album.album_artists).selectinload(AlbumArtist.artist))
        statement = statement.options(selectinload(Song.artist_songs).selectinload(ArtistSong.artist))
        statement = statement.options(selectinload(Song.genre_songs).selectinload(GenreSong.genre))
        statement = statement.options(selectinload(Song.external_ids))
        return statement

    # region Search

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        # The word in the title or the aliases of the song, or in the name or the aliases of one of its artists or albums
        title_condition = Song.title_searchable.contains(word, autoescape=True)
        aliases_condition = Song.aliases_searchable.contains(word, autoescape=True)

        artist_statement = select(ArtistSong.id)
        artist_statement = artist_statement.join(Artist, Artist.id == ArtistSong.artist_id)
        artist_statement = artist_statement.where(
            ArtistSong.song_id == Song.id,
            or_(
                Artist.name_searchable.contains(word, autoescape=True),
                Artist.aliases_searchable.contains(word, autoescape=True),
            ),
        )
        artist_statement = artist_statement.correlate(Song)

        album_statement = select(AlbumSong.id)
        album_statement = album_statement.join(Album, Album.id == AlbumSong.album_id)
        album_statement = album_statement.where(
            AlbumSong.song_id == Song.id,
            or_(
                Album.name_searchable.contains(word, autoescape=True),
                Album.aliases_searchable.contains(word, autoescape=True),
            ),
        )
        album_statement = album_statement.correlate(Song)

        return or_(title_condition, aliases_condition, artist_statement.exists(), album_statement.exists())

    # endregion

    # region Filters

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        match name:
            case "artist_ids":
                return self.build_artist_ids_condition(check_list_filter(name, value))
            case "album_ids":
                return self.build_album_ids_condition(check_list_filter(name, value))
            case "genre_ids":
                return self.build_genre_ids_condition(check_list_filter(name, value))
            case "playlist_ids":
                return self.build_playlist_ids_condition(check_list_filter(name, value))
            case "origins":
                return Song.origin.in_(check_list_filter(name, value))
            case "file_statuses":
                return Song.file_status.in_(check_list_filter(name, value))
            case "info_statuses":
                return Song.info_status.in_(check_list_filter(name, value))
            case "from_year":
                return self.build_primary_album_exists(Album.year >= check_year_filter(name, value))
            case "to_year":
                return self.build_primary_album_exists(Album.year <= check_year_filter(name, value))
            case "min_duration":
                return Song.duration >= check_count_filter(name, value)
            case "max_duration":
                return Song.duration <= check_count_filter(name, value)
            case "min_bit_rate":
                return Song.bit_rate >= check_count_filter(name, value)
            case "added_within_days":
                return Song.created_at >= utc_now() - timedelta(days=check_count_filter(name, value))
            case "deleted":
                check_true_filter(name, value)
                return Song.deleted_at.is_not(None)
            case "single" | "with_variant" | "temporary" | "blocked" | "without_artist" | "without_genre" | "without_year" | "without_cover" | "without_playlist" | "without_external_id" | "without_replaygain":
                check_true_filter(name, value)
                return self.build_true_filter_condition(name)
        return super().build_filter_condition(name, value)

    def build_true_filter_condition(self, name: str) -> ColumnElement[bool]:
        match name:
            case "single":
                return not_(self.build_has_album_condition())
            case "with_variant":
                return Song.variant.is_not(None)
            case "temporary":
                return Song.expires_at.is_not(None)
            case "blocked":
                return Song.block_meta.is_(True)
            case "without_artist":
                return not_(self.build_has_artist_condition())
            case "without_genre":
                return not_(self.build_has_genre_condition())
            case "without_year":
                return not_(self.build_primary_album_exists(Album.year.is_not(None)))
            case "without_cover":
                return and_(Song.cover.is_(None), not_(self.build_primary_album_exists(Album.cover.is_not(None))))
            case "without_playlist":
                return not_(self.build_has_playlist_condition())
            case "without_external_id":
                return not_(self.build_has_external_id_condition())
            case "without_replaygain":
                return Song.replaygain_track_gain.is_(None)
        raise InvalidInputError(f"Filter '{name}' has no condition")

    def build_artist_ids_condition(self, artist_ids: list[Any]) -> ColumnElement[bool]:
        statement = select(ArtistSong.id)
        statement = statement.where(ArtistSong.song_id == Song.id, ArtistSong.artist_id.in_(artist_ids))
        statement = statement.correlate(Song)
        return statement.exists()

    def build_album_ids_condition(self, album_ids: list[Any]) -> ColumnElement[bool]:
        statement = select(AlbumSong.id)
        statement = statement.where(AlbumSong.song_id == Song.id, AlbumSong.album_id.in_(album_ids))
        statement = statement.correlate(Song)
        return statement.exists()

    def build_genre_ids_condition(self, genre_ids: list[Any]) -> ColumnElement[bool]:
        statement = select(GenreSong.id)
        statement = statement.where(GenreSong.song_id == Song.id, GenreSong.genre_id.in_(genre_ids))
        statement = statement.correlate(Song)
        return statement.exists()

    def build_playlist_ids_condition(self, playlist_ids: list[Any]) -> ColumnElement[bool]:
        statement = select(PlaylistSong.id)
        statement = statement.where(PlaylistSong.song_id == Song.id, PlaylistSong.playlist_id.in_(playlist_ids))
        statement = statement.correlate(Song)
        return statement.exists()

    def build_has_album_condition(self) -> ColumnElement[bool]:
        statement = select(AlbumSong.id)
        statement = statement.where(AlbumSong.song_id == Song.id)
        statement = statement.correlate(Song)
        return statement.exists()

    def build_has_artist_condition(self) -> ColumnElement[bool]:
        statement = select(ArtistSong.id)
        statement = statement.where(ArtistSong.song_id == Song.id)
        statement = statement.correlate(Song)
        return statement.exists()

    def build_has_genre_condition(self) -> ColumnElement[bool]:
        statement = select(GenreSong.id)
        statement = statement.where(GenreSong.song_id == Song.id)
        statement = statement.correlate(Song)
        return statement.exists()

    def build_has_playlist_condition(self) -> ColumnElement[bool]:
        statement = select(PlaylistSong.id)
        statement = statement.where(PlaylistSong.song_id == Song.id)
        statement = statement.correlate(Song)
        return statement.exists()

    def build_has_external_id_condition(self) -> ColumnElement[bool]:
        statement = select(SongExternalId.id)
        statement = statement.where(SongExternalId.song_id == Song.id)
        statement = statement.correlate(Song)
        return statement.exists()

    def build_primary_album_exists(self, *conditions: ColumnElement[bool]) -> ColumnElement[bool]:
        # A primary album of the song that also meets the conditions
        statement = select(AlbumSong.id)
        statement = statement.join(Album, Album.id == AlbumSong.album_id)
        statement = statement.where(AlbumSong.song_id == Song.id, AlbumSong.is_primary.is_(True))
        statement = statement.where(*conditions)
        statement = statement.correlate(Song)
        return statement.exists()

    # endregion

    # region Sorts

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "title":
            return Song.title_searchable
        if name == "artist":
            return func.coalesce(self.build_first_artist_name(), "")
        if name == "album":
            return func.coalesce(self.build_primary_album_field(Album.name_searchable), "")
        if name == "year":
            return func.coalesce(self.build_primary_album_field(Album.year), 0)
        if name == "created_at":
            return Song.created_at
        if name == "track":
            return func.coalesce(self.build_track_position(self.get_single_album_id(filters)), 0)
        if name == "primary_track":
            return func.coalesce(self.build_primary_track_position(), 0)
        if name == "random":
            return func.random()
        return super().build_sort(name, filters)

    def build_first_artist_name(self) -> ColumnElement[Any]:
        # The name of the first credited artist, by the sort of the artist links
        statement = select(Artist.name_searchable)
        statement = statement.join(ArtistSong, ArtistSong.artist_id == Artist.id)
        statement = statement.where(ArtistSong.song_id == Song.id)
        statement = statement.order_by(ArtistSong.sort, ArtistSong.id)
        statement = statement.limit(1)
        statement = statement.correlate(Song)
        return statement.scalar_subquery()

    def build_primary_album_field(self, field: ColumnElement[Any]) -> ColumnElement[Any]:
        statement = select(field)
        statement = statement.join(AlbumSong, AlbumSong.album_id == Album.id)
        statement = statement.where(AlbumSong.song_id == Song.id, AlbumSong.is_primary.is_(True))
        statement = statement.limit(1)
        statement = statement.correlate(Song)
        return statement.scalar_subquery()

    def get_single_album_id(self, filters: dict[str, Any]) -> int:
        album_ids = filters.get("album_ids")
        if not isinstance(album_ids, list) or len(album_ids) != 1:
            raise InvalidInputError("Sort 'track' needs one album in album_ids")
        return album_ids[0]

    def build_track_position(self, album_id: int) -> ColumnElement[Any]:
        statement = select(self.build_album_position())
        statement = statement.where(AlbumSong.song_id == Song.id, AlbumSong.album_id == album_id)
        statement = statement.correlate(Song)
        return statement.scalar_subquery()

    def build_primary_track_position(self) -> ColumnElement[Any]:
        statement = select(self.build_album_position())
        statement = statement.where(AlbumSong.song_id == Song.id, AlbumSong.is_primary.is_(True))
        statement = statement.limit(1)
        statement = statement.correlate(Song)
        return statement.scalar_subquery()

    def build_album_position(self) -> ColumnElement[Any]:
        # Disc first, then track; a song without them goes after the numbered ones of its disc
        return func.coalesce(AlbumSong.disc, 1) * 10000 + func.coalesce(AlbumSong.track, 9999)

    def build_discography_order(self) -> list[ColumnElement[Any]]:
        # The year of the primary album, the songs without one last; then the album, one album apart from another of the
        # same name, and its tracklist
        year = self.build_primary_album_field(Album.year)
        return [
            year.is_(None),
            year,
            self.build_primary_album_field(Album.name_searchable),
            self.build_primary_album_field(Album.id),
            self.build_primary_track_position(),
            Song.title_searchable,
        ]

    # endregion
