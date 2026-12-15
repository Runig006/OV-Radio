from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.repositories.setting_repository import SettingRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class SettingService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SettingRepository(session))
