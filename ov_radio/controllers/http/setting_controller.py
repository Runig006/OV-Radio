from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.setting_service import SettingService


class SettingController(BasicCrudController):
    PREFIX: str = "settings"
    SERVICE_CLASS: type[BasicCrudService] = SettingService
