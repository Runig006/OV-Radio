from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.setting import Setting
from ov_radio.repositories.setting_repository import SettingRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.secret_cipher import get_secret_cipher

SECRET_TYPE = "secret"

# What a secret without a value holds
EMPTY_VALUES = (None, "")


class SettingService(BasicCrudService):
    # A secret is kept encrypted in the table (see SecretCipher) and read in clear through get_value and
    # get_values_by_prefix

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SettingRepository(session))

    async def register(self, key: str, setting_type: str, default: Any, options: dict[str, Any]) -> None:
        # A missing key is created with the default; an existing one takes the type and options of the code and keeps
        # its value. A secret saved in clear before it was encrypted is encrypted here. The types are int, float, string,
        # bool, secret, select (one of options["choices"]) and multiselect (a list of them)
        found = await self.repository.find_by_keys([key])
        if found:
            setting = found[0]
        else:
            setting = Setting(key=key, value=default)
        setting.type = setting_type
        setting.options = options
        if setting_type == SECRET_TYPE and not get_secret_cipher().is_encrypted(setting.value):
            setting.value = self.encrypt_value(setting.value)
        await self.repository.add_models([setting])
        await self.session.commit()

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The value of a secret goes in encrypted; the type comes from the row, or from the item that creates it
        secret_ids, secret_keys = await self.find_secret_rows(items)
        for item in items:
            if "value" not in item:
                continue
            is_secret = item.get("id") in secret_ids or item.get("key") in secret_keys or item.get("type") == SECRET_TYPE
            if is_secret:
                item["value"] = self.encrypt_value(item["value"])

    async def find_secret_rows(self, items: list[dict[str, Any]]) -> tuple[set[int], set[str]]:
        # The ids and keys of the saved secrets among the items
        ids = []
        keys = []
        for item in items:
            if "id" in item:
                ids.append(item["id"])
            elif "key" in item:
                keys.append(item["key"])
        settings = await self.repository.find_models_by_ids(ids)
        settings.extend(await self.repository.find_by_keys(keys))
        secret_ids = set()
        secret_keys = set()
        for setting in settings:
            if setting.type == SECRET_TYPE:
                secret_ids.add(setting.id)
                secret_keys.add(setting.key)
        return secret_ids, secret_keys

    def encrypt_value(self, value: Any) -> Any:
        if value in EMPTY_VALUES:
            return value
        return get_secret_cipher().encrypt(value)

    def read_value(self, setting: Setting) -> Any:
        # A secret comes out in clear
        if setting.type != SECRET_TYPE or setting.value in EMPTY_VALUES:
            return setting.value
        try:
            return get_secret_cipher().decrypt(setting.value)
        except ValueError as error:
            raise ValueError(f"Setting {setting.key}: {error}; set it again") from error

    async def get_value(self, key: str) -> Any:
        # Value of a registered key
        found = await self.repository.find_by_keys([key])
        if not found:
            raise LookupError(f"Setting {key} is not registered")
        return self.read_value(found[0])

    async def find_id_by_key(self, key: str) -> int:
        # The id of a registered key, to save its value through save
        found = await self.repository.find_by_keys([key])
        if not found:
            raise LookupError(f"Setting {key} is not registered")
        return found[0].id

    async def find_all_settings(self) -> list[Setting]:
        # Every row of the table, in the order of their ids
        return await self.repository.find_all_settings()

    async def get_values_by_prefix(self, prefix: str) -> dict[str, Any]:
        # Values of the keys that start with the prefix, keyed without it
        settings = await self.repository.find_by_key_prefix(prefix)
        values = {}
        for setting in settings:
            values[setting.key.removeprefix(prefix)] = self.read_value(setting)
        return values
