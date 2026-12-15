import hashlib
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.repositories.api_key_repository import ApiKeyRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class ApiKeyService(BasicCrudService):
    RELATION_KEYS = ("key",)

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ApiKeyRepository(session))

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # The key comes in plain and only its sha256 is stored
        for index, item in enumerate(items):
            if "key" in relations[index]:
                item["key_hash"] = hashlib.sha256(relations[index]["key"].encode()).hexdigest()
