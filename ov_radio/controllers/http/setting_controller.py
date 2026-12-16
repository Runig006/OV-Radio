from typing import Any

from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.models.base import Entity
from ov_radio.modules.base.settings_definitions import get_setting_definitions
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService


class SettingController(BasicCrudController):
    PREFIX: str = "settings"
    SERVICE_CLASS: type[BasicCrudService] = SettingService

    VIEW_PERMISSION: Permission = Permission.USERS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.USERS_MANAGE

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        # Every setting says whether it has a value; a secret never sends it
        values = super().serialize_model(model)
        values["is_set"] = model.value is not None and model.value != ""
        definition = get_setting_definitions().get(model.key)
        if definition is not None and definition.secret:
            values["value"] = None
        return values
