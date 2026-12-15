from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.api_key import ApiKey
from ov_radio.repositories.basic_repository import BasicRepository


class ApiKeyRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=ApiKey)
