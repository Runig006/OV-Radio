from typing import Any

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class UserService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=UserRepository(session))
        self.password_hasher = PasswordHasher()

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The password comes in plain and is stored as its argon2 hash
        for item in items:
            if "password" in item:
                item["password"] = self.password_hasher.hash(item["password"])
