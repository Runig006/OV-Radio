from typing import Any

from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.models.base import Entity
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.api_key_service import ApiKeyService


class ApiKeyController(BasicCrudController):
    PREFIX: str = "api-keys"
    SERVICE_CLASS: type[BasicCrudService] = ApiKeyService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # The key hash never leaves the server
        values = super().serialize_model(model)
        values.pop("key_hash")
        return values
