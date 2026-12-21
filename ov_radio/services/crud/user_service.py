from typing import Any

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.repositories.playlist_repository import PlaylistRepository
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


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
        # A user leaves the playlists shared with it, but not one where it is the only editor: it would have nobody
        playlist_ids = await PlaylistRepository(self.session).find_ids_edited_only_by(ids)
        if playlist_ids:
            message = f"The user is the only editor of the playlists {playlist_ids}: give them another first"
            raise InvalidInputError(message)
        await super().delete(ids)

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The password comes in plain and is stored as its argon2 hash
        for item in items:
            if "password" in item:
                item["password"] = self.password_hasher.hash(item["password"])
