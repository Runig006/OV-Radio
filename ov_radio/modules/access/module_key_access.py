from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.user import User
from ov_radio.services.crud.api_key_service import ApiKeyService


class ModuleKeyAccess:
    # The API keys as one module sees them: only the keys its users switched on for it. The module gets it already
    # bound to its name (Module.api_keys), so it never says which keys it wants, and the keys in clear never reach it

    def __init__(self, module_name: str) -> None:
        self.module_name = module_name

    async def find_user(self, session: AsyncSession, key: str) -> User | None:
        # The user of a key the client sent whole
        return await ApiKeyService(session).find_user_for_module(key, self.module_name)

    async def find_user_by_token(self, session: AsyncSession, user_name: str, token: str, salt: str) -> User | None:
        # The user named user_name, when token is md5(key + salt) of one of their keys
        return await ApiKeyService(session).find_user_by_token(user_name, token, salt, self.module_name)
