import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.models.work import WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.shared_crud_service import SharedCrudService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub


# What the sync keeps on a source, and the user that added it (user_id, whose accounts its works use); the user never sends it
SOURCE_STATE_KEYS = ("synced_at", "attempted_at", "last_error", "user_id")


class PlaylistService(SharedCrudService):
    # songs: {"song_id": 3, "source_id": None} in playlist order; users: {"user_id": 2, "can_edit": True}, the whole
    # list of who it is shared with, one editor at least
    RELATION_KEYS = ("songs", "users")
    WS_KIND = "playlists"
    NAME = "Playlist"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=PlaylistRepository(session))
        self.song_repository = SongRepository(session)

        # The temporary songs that lost their expiry in the transaction, announced after its commit
        self.freed_song_ids: list[int] = []

    async def changes_sources(self, items: list[dict[str, Any]]) -> bool:
        # Whether saving the items would add, change or remove a source: what brings new songs. The state of the sync
        # does not count, the front sends it back as it got it or not at all
        stored_by_id = {}
        ids = []
        for item in items:
            if "id" in item and "sources" in item:
                ids.append(item["id"])
        for playlist in await self.repository.find_models_by_ids(ids):
            stored_by_id[playlist.id] = playlist.sources or []
        for item in items:
            if "sources" not in item:
                continue
            stored = stored_by_id.get(item.get("id"), [])
            if self.describe_sources(item["sources"] or []) != self.describe_sources(stored):
                return True
        return False

    async def stamp_source_users(self, items: list[dict[str, Any]], user_id: int) -> None:
        # Each source keeps the user that added it, set here and never taken from the client: a source that was already
        # there keeps its user, a new one gets the user that saves
        stored_sources = await self.find_stored_sources(items)
        for item in items:
            for source in item.get("sources") or []:
                stored = stored_sources.get(source.get("id"))
                if stored is None:
                    source["user_id"] = user_id
                else:
                    source["user_id"] = stored.get("user_id")

    def describe_sources(self, sources: list[Any]) -> list[Any]:
        described = []
        for source in sources:
            if not isinstance(source, dict):
                described.append(source)
                continue
            values = {}
            for key, value in source.items():
                if key not in SOURCE_STATE_KEYS:
                    values[key] = value
            described.append(values)
        return described

    # endregion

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

    async def find_song_ids(self, playlist_id: int) -> list[int]:
        # Every song of the playlist that is not deleted, in playlist order: what a radio made from it gets
        await self.check_playlist_exists(playlist_id)
        return await self.repository.find_song_ids(playlist_id)

    async def add_songs(self, playlist_id: int, song_ids: list[int]) -> int:
        # The songs go to the end in the given order, by hand: without source, so no sync takes them out. The ones the
        # playlist has already, and the repeated ones, are skipped. How many went in
        await lock_for_save(self.session, self.repository.model.__tablename__)
        await self.check_playlist_exists(playlist_id)
        await self.check_songs_exist(song_ids)
        present_ids = await self.repository.find_present_song_ids(playlist_id, song_ids)
        sort = await self.repository.find_next_sort(playlist_id)
        entries = []
        for song_id in song_ids:
            if song_id in present_ids:
                continue
            present_ids.add(song_id)
            entries.append(PlaylistSong(playlist_id=playlist_id, song_id=song_id, sort=sort, source_id=None))
            sort += 1
        await self.repository.add_models(entries)
        entered_ids = []
        for entry in entries:
            entered_ids.append(entry.song_id)
        await self.free_songs_from_expiry(entered_ids)
        await self.session.commit()
        if entries:
            self.announce_changes([playlist_id], [])
        self.announce_freed_songs()
        return len(entries)

    async def remove_songs(self, playlist_id: int, song_ids: list[int]) -> int:
        # Every entry of those songs leaves the playlist and the songs stay in the library; the other entries keep their
        # order. How many entries went out
        await lock_for_save(self.session, self.repository.model.__tablename__)
        await self.check_playlist_exists(playlist_id)
        entries = await self.repository.find_entries_of_songs(playlist_id, song_ids)
        for entry in entries:
            await self.session.delete(entry)
        await self.session.flush()
        await self.session.commit()
        if entries:
            self.announce_changes([playlist_id], [])
        return len(entries)

    async def delete(self, ids: list[int]) -> None:
        # The syncs of the playlists go with them, ended or not: their playlist_id is only in their payload, and a
        # playlist made later can get the id of a deleted one
        await WorkService(self.session).delete_works_by_payload_ids([WorkType.SYNC_SOURCE], "playlist_id", ids)
        await super().delete(ids)

    async def save(self, items: list[dict[str, Any]]) -> list[Entity]:
        models = await super().save(items)
        self.announce_freed_songs()
        return models

    async def free_songs_from_expiry(self, song_ids: list[int]) -> None:
        # A temporary song that enters a playlist is kept for good: it loses its expiry in the same transaction
        songs = await self.song_repository.find_models_by_ids(song_ids, for_update=True)
        for song in songs:
            if song.expires_at is not None:
                song.expires_at = None
                self.freed_song_ids.append(song.id)
        await self.session.flush()

    def announce_freed_songs(self) -> None:
        # Always after the commit: the front reads the songs as soon as it knows
        if not self.freed_song_ids:
            return
        get_ws_hub().publish_change("songs", self.freed_song_ids, [])
        self.freed_song_ids = []

    async def check_playlist_exists(self, playlist_id: int) -> None:
        if not await self.repository.find_models_by_ids([playlist_id]):
            raise NotFoundError(f"Playlist {playlist_id} does not exist")

    async def check_songs_exist(self, song_ids: list[int]) -> None:
        # A deleted song is not in the library any more: it goes in no playlist
        found_ids = set()
        for song in await self.song_repository.find_models_by_ids(song_ids):
            if song.deleted_at is None:
                found_ids.add(song.id)
        missing_ids = []
        for song_id in song_ids:
            if song_id not in found_ids and song_id not in missing_ids:
                missing_ids.append(song_id)
        if missing_ids:
            raise NotFoundError(f"Songs {missing_ids} do not exist")

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # A new source gets its id; a new or changed ref is checked by its module; a source keeps the state of the sync
        # when it comes without it. A new playlist comes with its editor
        await self.read_saved_users(items, relations)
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
        song_ids = []
        for playlist_songs in songs_by_playlist.values():
            for sort, playlist_song in enumerate(playlist_songs):
                playlist_song["sort"] = sort
                if playlist_song["song_id"] not in song_ids:
                    song_ids.append(playlist_song["song_id"])
        await self.free_songs_from_expiry(song_ids)
        await self.replace_children(songs_by_playlist, PlaylistSong, "playlist_id")
        await self.save_users(models, relations)
