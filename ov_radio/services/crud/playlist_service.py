import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


# What the sync keeps on a source; the user never sends it
SOURCE_STATE_KEYS = ("synced_at", "attempted_at", "last_error")


class PlaylistService(BasicCrudService):
    # songs: {"song_id": 3, "source_id": None} in playlist order
    RELATION_KEYS = ("songs",)
    WS_KIND = "playlists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=PlaylistRepository(session))
        self.song_repository = SongRepository(session)

    async def find_plain_by_ids(self, ids: list[int]) -> list[Entity]:
        # The rows alone, without their entries
        return await self.repository.find_models_by_ids(ids)

    async def list_songs(self, playlist_id: int, cursor: str | None, limit: int) -> tuple[list[Song], str | None, int]:
        # The songs of one stretch of the playlist, in playlist order; a song that is twice comes twice
        playlists = await self.repository.find_models_by_ids([playlist_id])
        if not playlists:
            raise NotFoundError(f"Playlist {playlist_id} does not exist")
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

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # A new source gets its id; a new or changed ref is checked by its module; a source keeps the state of the sync
        # when it comes without it
        stored_sources = await self.find_stored_sources(items)
        for item in items:
            for position, source in enumerate(item.get("sources") or []):
                if "id" not in source:
                    source["id"] = str(uuid.uuid7())
                stored = stored_sources.get(source["id"])
                if stored is None or stored["type"] != source["type"] or stored["ref"] != source["ref"]:
                    self.check_source(position, source)
                for key in SOURCE_STATE_KEYS:
                    if key not in source:
                        source[key] = stored.get(key) if stored is not None else None

    async def find_stored_sources(self, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        # The sources the playlists of the items have now, by id
        ids = []
        for item in items:
            if "id" in item and "sources" in item:
                ids.append(item["id"])
        stored_sources = {}
        for playlist in await self.repository.find_models_by_ids(ids):
            for source in playlist.sources or []:
                stored_sources[source["id"]] = source
        return stored_sources

    def check_source(self, position: int, source: dict[str, Any]) -> None:
        try:
            get_module_registry().check_source_ref(source["type"], source["ref"])
        except InvalidRefError as error:
            raise InvalidRefError(f"Source {position + 1}: {error}") from error

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        songs_by_playlist = self.collect_children(models, relations, "songs")
        for playlist_songs in songs_by_playlist.values():
            for sort, playlist_song in enumerate(playlist_songs):
                playlist_song["sort"] = sort
        await self.replace_children(songs_by_playlist, PlaylistSong, "playlist_id")
