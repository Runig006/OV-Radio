from typing import Any

from sqlalchemy import Select, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.artist import Artist
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.repositories.basic_repository import BasicRepository, check_count_filter, check_list_filter, check_true_filter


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

    # region Merge

    async def move_song_links(self, from_artist_id: int, to_artist_id: int) -> list[int]:
        # The songs of one artist go to the other. A song that already has the kept artist loses the link of the
        # removed one, and takes its primary mark. Through the session objects: the change tracker must see them.
        # Answers the ids of the songs that changed
        kept_links_by_song = {}
        for link in await self.find_song_links(to_artist_id):
            kept_links_by_song[link.song_id] = link
        song_ids = []
        for link in await self.find_song_links(from_artist_id):
            song_ids.append(link.song_id)
            if link.song_id in kept_links_by_song:
                if link.is_primary:
                    kept_links_by_song[link.song_id].is_primary = True
                await self.session.delete(link)
                continue
            link.artist_id = to_artist_id
        await self.session.flush()
        return song_ids

    async def find_song_links(self, artist_id: int) -> list[ArtistSong]:
        statement = select(ArtistSong)
        statement = statement.where(ArtistSong.artist_id == artist_id)
        statement = statement.order_by(ArtistSong.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def move_album_links(self, from_artist_id: int, to_artist_id: int) -> list[int]:
        # The albums of one artist go to the other, in the same place of their credits; an album that already has the
        # kept artist loses the link of the removed one. Answers the ids of the albums that changed
        statement = select(AlbumArtist.album_id)
        statement = statement.where(AlbumArtist.artist_id == to_artist_id)
        result = await self.session.scalars(statement)
        album_ids_with_kept = set(result.all())

        statement = select(AlbumArtist)
        statement = statement.where(AlbumArtist.artist_id == from_artist_id)
        statement = statement.order_by(AlbumArtist.id)
        result = await self.session.scalars(statement)
        album_ids = []
        for link in result.all():
            album_ids.append(link.album_id)
            if link.album_id in album_ids_with_kept:
                await self.session.delete(link)
                continue
            link.artist_id = to_artist_id
        await self.session.flush()
        return album_ids

    async def move_external_ids(self, from_artist_id: int, to_artist_id: int) -> None:
        # An external id the kept artist already has is dropped, the others move
        statement = select(ArtistExternalId)
        statement = statement.where(ArtistExternalId.artist_id == to_artist_id)
        result = await self.session.scalars(statement)
        kept_triples = set()
        for external_id in result.all():
            kept_triples.add((external_id.provider, external_id.key_type, external_id.external_id))

        statement = select(ArtistExternalId)
        statement = statement.where(ArtistExternalId.artist_id == from_artist_id)
        statement = statement.order_by(ArtistExternalId.id)
        result = await self.session.scalars(statement)
        for external_id in result.all():
            if (external_id.provider, external_id.key_type, external_id.external_id) in kept_triples:
                await self.session.delete(external_id)
                continue
            external_id.artist_id = to_artist_id
        await self.session.flush()

    # endregion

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
        return Artist.name_searchable.contains(word, autoescape=True)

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
