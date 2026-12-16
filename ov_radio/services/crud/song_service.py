from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.base import Entity
from ov_radio.models.base import utc_now
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class SongService(BasicCrudService):
    # artists and albums: objects with id and is_primary; genre_ids: ids only, in credit order
    RELATION_KEYS = ("artists", "genre_ids", "albums", "external_ids")
    WS_KIND = "songs"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SongRepository(session))

    async def find_songs_by_external_ids(self, provider: str, external_ids: list[str]) -> list[Song]:
        return await self.repository.find_songs_by_external_ids(provider, external_ids)

    async def find_song_ids_by_file_status(self, file_status: int) -> list[int]:
        return await self.repository.find_song_ids_by_file_status(file_status)

    async def delete(self, ids: list[int]) -> None:
        # Soft delete: the rows and external ids stay, the file goes to trash through the change tracker
        songs = await self.repository.find_models_by_ids(ids, for_update=True)
        deleted_at = utc_now()
        for song in songs:
            song.deleted_at = deleted_at
            song.file = None
        playlist_ids = await self.repository.find_playlist_ids_by_song_ids(ids)
        await self.repository.delete_children_of(PlaylistSong, "song_id", ids)
        await self.session.flush()
        await self.session.commit()
        self.announce_changes([], ids)
        # The playlists that had them lost those entries
        if playlist_ids:
            get_ws_hub().publish_change("playlists", playlist_ids, [])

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

