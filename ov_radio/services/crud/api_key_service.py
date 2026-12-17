import secrets
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.api_key import ApiKey
from ov_radio.repositories.api_key_repository import ApiKeyRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.secret_cipher import get_secret_cipher

# Random bytes of a key, given as hexadecimal text
KEY_BYTES = 32

# What only create_key writes: a saved key keeps them
SECRET_COLUMNS = ("key_hash", "key_encrypted")


class ApiKeyService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ApiKeyRepository(session))

    async def create_key(self, user_id: int, name: str) -> tuple[ApiKey, str]:
        # The key is made here, never by the client, and given back only now; the row keeps its lookup hash and its
        # encrypted copy
        key = secrets.token_hex(KEY_BYTES)
        cipher = get_secret_cipher()
        item = {
            "user_id": user_id,
            "name": name,
            "key_hash": cipher.make_lookup_hash(key),
            "key_encrypted": cipher.encrypt(key),
        }
        saved = await self.save([item])
        return saved[0], key

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # Only the name of a saved key changes
        for item in items:
            if "id" in item:
                for column in SECRET_COLUMNS:
                    item.pop(column, None)

    async def find_by_key(self, key: str) -> ApiKey | None:
        # The row of a key a client sends whole: OpenSubsonic apiKey, p=, a Bearer
        return await self.repository.find_by_key_hash(get_secret_cipher().make_lookup_hash(key))

    async def list_plain_keys(self, user_id: int) -> list[str]:
        # The keys of a user in clear, for the Subsonic token (t = md5(key + salt)), which never carries the key
        cipher = get_secret_cipher()
        keys = []
        for api_key in await self.repository.find_encrypted_by_user_id(user_id):
            keys.append(cipher.decrypt(api_key.key_encrypted))
        return keys
