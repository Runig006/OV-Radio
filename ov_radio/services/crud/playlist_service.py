import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database import lock_for_save
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.playlist_user import PlaylistUser
from ov_radio.models.song import Song
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


# What the sync keeps on a source; the user never sends it
SOURCE_STATE_KEYS = ("synced_at", "attempted_at", "last_error")


class PlaylistService(BasicCrudService):
    # songs: {"song_id": 3, "source_id": None} in playlist order; users: {"user_id": 2, "can_edit": True}, the whole
    # list of who it is shared with, one editor at least
    RELATION_KEYS = ("songs", "users")
    WS_KIND = "playlists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=PlaylistRepository(session))
        self.song_repository = SongRepository(session)
        self.user_repository = UserRepository(session)

    # region Access

    async def read_access(self, playlist_ids: list[int], user_id: int) -> dict[int, bool]:
        # Of the playlists the user can see, whether the user edits each: True for its editors, False for the ones it
        # is shared with to read and for the public ones of the others
        flags = await self.repository.find_edit_flags(playlist_ids, user_id)
        access = {}
        for playlist in await self.repository.find_models_by_ids(playlist_ids):
            if playlist.id in flags:
                access[playlist.id] = flags[playlist.id]
            elif playlist.public:
                access[playlist.id] = False
        return access

    async def check_can_see(self, playlist_ids: list[int], user_id: int) -> dict[int, bool]:
        # A private playlist not shared with the user is, for it, one that does not exist
        access = await self.read_access(playlist_ids, user_id)
        missing_ids = []
        for playlist_id in playlist_ids:
            if playlist_id not in access and playlist_id not in missing_ids:
                missing_ids.append(playlist_id)
        if missing_ids:
            raise NotFoundError(f"Playlists {missing_ids} do not exist")
        return access

    async def check_can_edit(self, playlist_ids: list[int], user_id: int) -> None:
        access = await self.check_can_see(playlist_ids, user_id)
        read_only_ids = []
        for playlist_id in playlist_ids:
            if not access[playlist_id] and playlist_id not in read_only_ids:
                read_only_ids.append(playlist_id)
        if read_only_ids:
            raise ForbiddenError(f"Playlists {read_only_ids} are read only for you")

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
        await self.session.commit()
        if entries:
            self.announce_changes([playlist_id], [])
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
        for index, item in enumerate(items):
            if "users" in relations[index]:
                relations[index]["users"] = self.read_users(relations[index]["users"])
            elif "id" not in item:
                raise InvalidInputError("A new Playlist needs its users, one editor at least")
        await self.check_users_exist(relations)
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

    def read_users(self, users: Any) -> list[dict[str, Any]]:
        # The users as rows of playlist_users: each user once, and one that edits at least
        if not isinstance(users, list):
            raise InvalidInputError("The users of a Playlist are a list")
        rows = []
        user_ids = set()
        has_editor = False
        for user in users:
            if not isinstance(user, dict) or not isinstance(user.get("user_id"), int):
                raise InvalidInputError("Each user of a Playlist is {user_id, can_edit}")
            can_edit = user.get("can_edit", False)
            if not isinstance(can_edit, bool):
                raise InvalidInputError("The can_edit of a user of a Playlist is true or false")
            if user["user_id"] in user_ids:
                raise InvalidInputError(f"User {user['user_id']} is twice in the users of the Playlist")
            user_ids.add(user["user_id"])
            if can_edit:
                has_editor = True
            rows.append({"user_id": user["user_id"], "can_edit": can_edit})
        if not has_editor:
            raise InvalidInputError("A Playlist needs one editor at least")
        return rows

    async def check_users_exist(self, relations: list[dict[str, Any]]) -> None:
        user_ids = []
        for item_relations in relations:
            for user in item_relations.get("users", []):
                if user["user_id"] not in user_ids:
                    user_ids.append(user["user_id"])
        if not user_ids:
            return
        found_ids = set()
        for user in await self.user_repository.find_models_by_ids(user_ids):
            found_ids.add(user.id)
        missing_ids = []
        for user_id in user_ids:
            if user_id not in found_ids:
                missing_ids.append(user_id)
        if missing_ids:
            raise NotFoundError(f"Users {missing_ids} do not exist")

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
        users_by_playlist = self.collect_children(models, relations, "users")
        await self.replace_children(users_by_playlist, PlaylistUser, "playlist_id")
