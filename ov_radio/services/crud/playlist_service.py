from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class PlaylistService(BasicCrudService):
    # songs: {"song_id": 3, "source_id": None} in playlist order
    RELATION_KEYS = ("songs",)
    WS_KIND = "playlists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=PlaylistRepository(session))

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        songs_by_playlist = self.collect_children(models, relations, "songs")
        for playlist_songs in songs_by_playlist.values():
            for sort, playlist_song in enumerate(playlist_songs):
                playlist_song["sort"] = sort
        await self.replace_children(songs_by_playlist, PlaylistSong, "playlist_id")
