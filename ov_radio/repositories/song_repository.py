from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song import Song
from ov_radio.repositories.basic_repository import BasicRepository


class SongRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Song)

    def build_detail_query(self) -> Select:
        statement = select(Song)
        statement = statement.options(selectinload(Song.album_songs).selectinload(AlbumSong.album))
        statement = statement.options(selectinload(Song.artist_songs).selectinload(ArtistSong.artist))
        statement = statement.options(selectinload(Song.genre_songs).selectinload(GenreSong.genre))
        statement = statement.options(selectinload(Song.external_ids))
        return statement
