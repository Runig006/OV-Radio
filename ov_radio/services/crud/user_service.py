from typing import Any

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database import lock_for_save
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.playlist import Playlist
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService


class UserService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=UserRepository(session))
        self.password_hasher = PasswordHasher()

    async def search_names(self, text: str, limit: int) -> list[dict[str, Any]]:
        # The users whose name has the text, as {id, name} in name order: what sharing a playlist shows of them
        names = []
        for user_id, name in await self.repository.search_names(text, limit):
            names.append({"id": user_id, "name": name})
        return names

    async def delete(self, ids: list[int]) -> None:
        # The users leave the playlists shared with them. A playlist that would be left without editors passes to the
        # one user that reads it; with nobody or several to read it, the users stay. The lock of the playlists keeps a
        # share saved meanwhile out
        await lock_for_save(self.session, Playlist.__tablename__)
        playlist_repository = PlaylistRepository(self.session)
        shared_ids = await playlist_repository.find_ids_shared_with(ids)
        orphan_ids = await playlist_repository.find_ids_left_without_editor(ids)
        readers_by_playlist = {}
        for reader in await playlist_repository.find_readers_but(orphan_ids, ids):
            readers_by_playlist.setdefault(reader.playlist_id, []).append(reader)

        blocked_ids = []
        for playlist_id in orphan_ids:
            if len(readers_by_playlist.get(playlist_id, [])) != 1:
                blocked_ids.append(playlist_id)
        if blocked_ids:
            raise InvalidInputError(f"The playlists {blocked_ids} would have no editor: give them another first")

        for playlist_id in orphan_ids:
            readers_by_playlist[playlist_id][0].can_edit = True
        await self.session.flush()
        await super().delete(ids)
        # The ones that still see the playlists read who they are shared with now
        PlaylistService(self.session).announce_changes(shared_ids, [])

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The password comes in plain and is stored as its argon2 hash
        for item in items:
            if "password" in item:
                item["password"] = self.password_hasher.hash(item["password"])
