import hashlib
import hmac
import secrets
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.api_key import ApiKey
from ov_radio.models.user import User
from ov_radio.repositories.api_key_repository import ApiKeyRepository
from ov_radio.repositories.user_repository import UserRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.secret_cipher import get_secret_cipher

# Random bytes of a key, given as hexadecimal text
KEY_BYTES = 32

# What only create_key writes: a saved key keeps them
SECRET_COLUMNS = ("key_hash", "key_encrypted")

# The one name in modules that is not a module: the core API itself
CORE_EXTERNAL_API_KEY = "core_external_api_key"


class ApiKeyService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ApiKeyRepository(session))
        self.user_repository = UserRepository(session)

    async def create_key(self, user_id: int, name: str, modules: list[str]) -> tuple[ApiKey, str]:
        # The key is made here, never by the client, and given back only now; the row keeps its lookup hash and its
        # encrypted copy
        key = secrets.token_hex(KEY_BYTES)
        cipher = get_secret_cipher()
        item = {
            "user_id": user_id,
            "name": name,
            "key_hash": cipher.make_lookup_hash(key),
            "key_encrypted": cipher.encrypt(key),
            "modules": modules,
        }
        saved = await self.save([item])
        return saved[0], key

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # Only the name and the modules of a saved key change
        for item in items:
            if "id" in item:
                for column in SECRET_COLUMNS:
                    item.pop(column, None)

    async def find_by_key(self, key: str) -> ApiKey | None:
        # The row of a key a client sends whole: OpenSubsonic apiKey, p=, a Bearer
        return await self.repository.find_by_key_hash(get_secret_cipher().make_lookup_hash(key))

    async def find_user_for_module(self, key: str, module_name: str) -> User | None:
        # The user of a key a client sends whole (OpenSubsonic apiKey, p=, a Bearer), when the key opens the module
        api_key = await self.find_by_key(key)
        if api_key is None or module_name not in api_key.modules:
            return None
        users = await self.user_repository.find_models_by_ids([api_key.user_id])
        return users[0]

    async def find_user_by_token(self, user_name: str, token: str, salt: str, module_name: str) -> User | None:
        # The Subsonic token is md5(key + salt) of one of the keys of the user that open the module. The keys are
        # read in clear only here and never leave
        user = await self.user_repository.find_by_name(user_name)
        if user is None:
            return None
        cipher = get_secret_cipher()
        for api_key in await self.repository.find_encrypted_by_user_id(user.id):
            if module_name not in api_key.modules:
                continue
            expected = hashlib.md5((cipher.decrypt(api_key.key_encrypted) + salt).encode("utf-8")).hexdigest()
            if hmac.compare_digest(expected, token.lower()):
                return user
        return None
