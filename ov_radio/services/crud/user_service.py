from typing import Any

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.user import Permission
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService

# The permissions somebody always keeps. A permission is only given by a user that has it, so one that nobody had could
# not be given again: without these two nobody would reach the users or the settings
KEPT_PERMISSIONS = (Permission.USERS_MANAGE, Permission.SETTINGS_MANAGE)


class UserService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=UserRepository(session))
        self.password_hasher = PasswordHasher()

    async def search_names(self, text: str, limit: int) -> list[dict[str, Any]]:
        # The users whose name has the text, as {id, name} in name order: what sharing a playlist shows of them
        names = []
        for user_id, name in await self.repository.search_names(text, limit):
            found = {
                "id": user_id,
                "name": name,
            }
            names.append(found)
        return names

    async def delete(self, ids: list[int]) -> None:
        # The users leave the playlists and radios shared with them. What would be left without editors passes to the one
        # user that reads it; with nobody or several to read it, the users stay. The works that used their accounts
        # lose them: the payload of a work only keeps the id, which a new user may get
        await lock_for_save(self.session, self.repository.model.__tablename__)
        for permission in KEPT_PERMISSIONS:
            await self.check_holder_is_left(permission, ids, 0)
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
        await self.check_saved_holders(items)

    async def check_saved_holders(self, items: list[dict[str, Any]]) -> None:
        # The users whose permissions change and, for each permission somebody keeps, how many of the saved ones have it
        # after the save
        changed_ids = []
        for item in items:
            if "permissions" in item and "id" in item:
                changed_ids.append(item["id"])
        if not changed_ids:
            return
        for permission in KEPT_PERMISSIONS:
            holder_count = 0
            for item in items:
                if "permissions" in item and permission.value in item["permissions"]:
                    holder_count = holder_count + 1
            await self.check_holder_is_left(permission, changed_ids, holder_count)

    async def check_holder_is_left(self, permission: Permission, changed_ids: list[int], holder_count: int) -> None:
        # Somebody has to be left with the permission, or nobody could give it back: the last users that have it are not
        # all deleted, nor lose it. changed_ids are the users deleted or saved with other permissions, and holder_count
        # how many of the saved ones have it. A database where nobody has it is left as it is
        if holder_count > 0:
            return
        if await self.repository.count_users_with_permission(permission.value, changed_ids) > 0:
            return
        if await self.repository.count_users_with_permission(permission.value, []) > 0:
            raise InvalidInputError(f"At least one user has to keep the permission {permission.value}")
