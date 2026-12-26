from typing import Any

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService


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
        # The users leave the playlists and radios shared with them. What would be left without editors passes to the one
        # user that reads it; with nobody or several to read it, the users stay. The works that used their accounts
        # lose them: the payload of a work only keeps the id, which a new user may get
        playlist_service = PlaylistService(self.session)
        radio_service = RadioService(self.session)
        shared_playlist_ids = await playlist_service.hand_over_to_readers(ids)
        shared_radio_ids = await radio_service.hand_over_to_readers(ids)
        await WorkService(self.session).clear_account_users(ids)
        await super().delete(ids)
        # The ones that still see them read who they are shared with now
        playlist_service.announce_changes(shared_playlist_ids, [])
        radio_service.announce_changes(shared_radio_ids, [])

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The password comes in plain and is stored as its argon2 hash
        for item in items:
            if "password" in item:
                item["password"] = self.password_hasher.hash(item["password"])
