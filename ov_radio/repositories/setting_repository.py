from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.setting import Setting
from ov_radio.repositories.basic_repository import BasicRepository


class SettingRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Setting)
