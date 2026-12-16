from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.setting import Setting
from ov_radio.repositories.setting_repository import SettingRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class SettingService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SettingRepository(session))

    async def register(self, key: str, setting_type: str, default: Any, options: dict[str, Any]) -> None:
        # A missing key is created with the default; an existing one takes the type and options of the code and keeps
        # its value
        found = await self.repository.find_by_keys([key])
        if found:
            setting = found[0]
        else:
            setting = Setting(key=key, value=default)
        setting.type = setting_type
        setting.options = options
        await self.repository.add_models([setting])
        await self.session.commit()

    async def get_value(self, key: str) -> Any:
        # Value of a registered key
        found = await self.repository.find_by_keys([key])
        if not found:
            raise LookupError(f"Setting {key} is not registered")
        return found[0].value

    async def get_values_by_prefix(self, prefix: str) -> dict[str, Any]:
        # Values of the keys that start with the prefix, keyed without it
        settings = await self.repository.find_by_key_prefix(prefix)
        values = {}
        for setting in settings:
            values[setting.key.removeprefix(prefix)] = setting.value
        return values
