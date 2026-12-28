from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.repositories.shared_repository import SharedRepository
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class SharedCrudService(BasicCrudService):
    # The service of a table whose rows are shared with users, to edit or to read, and can be public: playlists and radios.
    # Its repository is a SharedRepository. Each kind says its name for the errors, singular and capitalized

    NAME: str

    def __init__(self, session: AsyncSession, repository: SharedRepository):
        super().__init__(session=session, repository=repository)
        self.user_repository = UserRepository(session)

    # region Access

    async def read_access(self, row_ids: list[int], user_id: int) -> dict[int, bool]:
        # Of the rows the user can see, whether the user edits each: True for its editors, False for the ones it is shared
        # with to read and for the public ones of the others
        flags = await self.repository.find_edit_flags(row_ids, user_id)
        access = {}
        for row in await self.repository.find_models_by_ids(row_ids):
            if row.id in flags:
                access[row.id] = flags[row.id]
            elif row.public:
                access[row.id] = False
        return access

    async def check_can_see(self, row_ids: list[int], user_id: int) -> dict[int, bool]:
        # A private row not shared with the user is, for it, one that does not exist
        access = await self.read_access(row_ids, user_id)
        missing_ids = []
        for row_id in row_ids:
            if row_id not in access and row_id not in missing_ids:
                missing_ids.append(row_id)
        if missing_ids:
            raise NotFoundError(f"{self.NAME}s {missing_ids} do not exist")
        return access

    async def check_can_edit(self, row_ids: list[int], user_id: int) -> None:
        access = await self.check_can_see(row_ids, user_id)
        read_only_ids = []
        for row_id in row_ids:
            if not access[row_id] and row_id not in read_only_ids:
                read_only_ids.append(row_id)
        if read_only_ids:
            raise ForbiddenError(f"{self.NAME}s {read_only_ids} are read only for you")

    # endregion

    # region Users

    async def hand_over_to_readers(self, user_ids: list[int]) -> list[int]:
        # The users are going to be deleted: they leave the rows shared with them. A row that would be left without editors
        # passes to the one user that reads it; with nobody or several to read it, the users stay. The lock keeps a share
        # saved meanwhile out. The ids of the rows that were shared with the users
        await lock_for_save(self.session, self.repository.model.__tablename__)
        shared_ids = await self.repository.find_ids_shared_with(user_ids)
        orphan_ids = await self.repository.find_ids_left_without_editor(user_ids)
        readers_by_row = {}
        for reader in await self.repository.find_readers_but(orphan_ids, user_ids):
            readers_by_row.setdefault(getattr(reader, self.repository.users_owner.key), []).append(reader)

        blocked_ids = []
        for row_id in orphan_ids:
            if len(readers_by_row.get(row_id, [])) != 1:
                blocked_ids.append(row_id)
        if blocked_ids:
            raise InvalidInputError(f"The {self.NAME.lower()}s {blocked_ids} would have no editor: give them another first")

        for row_id in orphan_ids:
            readers_by_row[row_id][0].can_edit = True
        await self.session.flush()
        return shared_ids

    def read_users(self, users: Any) -> list[dict[str, Any]]:
        # The users as rows of the users table: each user once, and one that edits at least
        if not isinstance(users, list):
            raise InvalidInputError(f"The users of a {self.NAME} are a list")
        rows = []
        user_ids = set()
        has_editor = False
        for user in users:
            if not isinstance(user, dict) or not isinstance(user.get("user_id"), int):
                raise InvalidInputError(f"Each user of a {self.NAME} is {{user_id, can_edit}}")
            can_edit = user.get("can_edit", False)
            if not isinstance(can_edit, bool):
                raise InvalidInputError(f"The can_edit of a user of a {self.NAME} is true or false")
            if user["user_id"] in user_ids:
                raise InvalidInputError(f"User {user['user_id']} is twice in the users of the {self.NAME}")
            user_ids.add(user["user_id"])
            if can_edit:
                has_editor = True
            row = {
                "user_id": user["user_id"],
                "can_edit": can_edit,
            }
            rows.append(row)
        if not has_editor:
            raise InvalidInputError(f"A {self.NAME} needs one editor at least")
        return rows

    async def read_saved_users(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The users of each item are checked, and they exist; a new row comes with its editor
        for index, item in enumerate(items):
            if "users" in relations[index]:
                relations[index]["users"] = self.read_users(relations[index]["users"])
            elif "id" not in item:
                raise InvalidInputError(f"A new {self.NAME} needs its users, one editor at least")
        await self.check_users_exist(relations)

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

    async def save_users(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        users_by_row = self.collect_children(models, relations, "users")
        await self.replace_children(users_by_row, self.repository.users_model, self.repository.users_owner.key)

    # endregion
