from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class PlaylistService(BasicCrudService):
    # songs: {"song_id": 3, "source_id": None} in playlist order
    RELATION_KEYS = ("songs",)
    WS_KIND = "playlists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=PlaylistRepository(session))
        self.song_repository = SongRepository(session)

    async def list_songs(self, playlist_id: int, cursor: str | None, limit: int) -> tuple[list[Song], str | None, int]:
        # The songs of one stretch of the playlist, in playlist order; a song that is twice comes twice
        playlists = await self.repository.find_models_by_ids([playlist_id])
        if not playlists:
            raise LookupError(f"Playlist {playlist_id} does not exist")
        entries, next_cursor, total = await self.repository.scroll_entries(playlist_id, cursor, limit)
        song_ids = []
        for entry in entries:
            song_ids.append(entry.song_id)
        songs = await self.song_repository.find_detailed_models_by_ids(song_ids)
        songs_by_id = {}
        for song in songs:
            songs_by_id[song.id] = song
        ordered_songs = []
        for entry in entries:
            ordered_songs.append(songs_by_id[entry.song_id])
        return ordered_songs, next_cursor, total

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        songs_by_playlist = self.collect_children(models, relations, "songs")
        for playlist_songs in songs_by_playlist.values():
            for sort, playlist_song in enumerate(playlist_songs):
                playlist_song["sort"] = sort
        await self.replace_children(songs_by_playlist, PlaylistSong, "playlist_id")
