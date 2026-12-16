from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.basic_repository import BasicRepository


class SongRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Song)

    async def find_id_by_external_id(self, provider: str, external_id: str) -> int | None:
        # The song that has the external id, if any (provider and external id are unique together)
        statement = select(SongExternalId.song_id).where(
            SongExternalId.provider == provider,
            SongExternalId.external_id == external_id,
        )
        return await self.session.scalar(statement)

    async def find_songs_by_external_ids(self, provider: str, external_ids: list[str]) -> list[Song]:
        # Songs that have an external id of the provider in the list, with their external ids and artists loaded
        id_statement = select(SongExternalId.song_id).where(
            SongExternalId.provider == provider,
            SongExternalId.external_id.in_(external_ids),
        )
        statement = select(Song)
        statement = statement.where(Song.id.in_(id_statement))
        statement = statement.options(selectinload(Song.external_ids))
        statement = statement.options(selectinload(Song.artist_songs).selectinload(ArtistSong.artist))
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

    def build_list_query(self) -> Select:
        # Deleted songs leave the lists
        statement = super().build_list_query()
        statement = statement.where(Song.deleted_at.is_(None))
        return statement

    def build_detail_query(self) -> Select:
        statement = select(Song)
        statement = statement.options(selectinload(Song.album_songs).selectinload(AlbumSong.album))
        statement = statement.options(selectinload(Song.artist_songs).selectinload(ArtistSong.artist))
        statement = statement.options(selectinload(Song.genre_songs).selectinload(GenreSong.genre))
        statement = statement.options(selectinload(Song.external_ids))
        return statement
