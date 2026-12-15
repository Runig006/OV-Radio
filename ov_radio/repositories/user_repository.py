from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository


class UserRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=User)
