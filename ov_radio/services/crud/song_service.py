from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.base import Entity
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class SongService(BasicCrudService):
    # artists and albums: objects with id and is_primary; genre_ids: ids only, in credit order
    RELATION_KEYS = ("artists", "genre_ids", "albums", "external_ids")

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SongRepository(session))

    def ensure_one_primary(self, entries: list[dict[str, Any]], message: str) -> None:
        # Validate one primary entry; if none, mark the first as primary
        primary_count = 0
        for entry in entries:
            if entry.get("is_primary"):
                primary_count = primary_count + 1
        if primary_count > 1:
            raise ValueError(message)
        if primary_count == 0 and len(entries) > 0:
            entries[0]["is_primary"] = True

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # One primary artist and one primary album per song; if none is sent, the first one
        for relation in relations:
            if "artists" in relation:
                self.ensure_one_primary(relation["artists"], "A song can have only one primary artist")
                counter = 0
                for artist_entry in relation["artists"]:
                    artist_entry["sort"] = counter
                    counter = counter + 1
            if "albums" in relation:
                self.ensure_one_primary(relation["albums"], "A song can have only one primary album")

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        artists_by_song = self.collect_children(models, relations, "artists")
        await self.replace_children(artists_by_song, ArtistSong, "song_id")
        genre_links_by_song = self.collect_links(models, relations, "genre_ids", "genre_id")
        await self.replace_children(genre_links_by_song, GenreSong, "song_id")
        albums_by_song = self.collect_children(models, relations, "albums")
        await self.replace_children(albums_by_song, AlbumSong, "song_id")
        external_ids_by_song = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_song, SongExternalId, "song_id")

