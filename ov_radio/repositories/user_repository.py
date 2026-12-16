from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository


class UserRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=User)

    async def find_by_name(self, name: str) -> User | None:
        statement = select(User).where(User.name == name)
        return await self.session.scalar(statement)
