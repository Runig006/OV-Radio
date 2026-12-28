from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.device import Device
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.repositories.device_repository import DeviceRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.radio_service import RadioService

MAXIMUM_VOLUME = 100
MAXIMUM_LABEL_LENGTH = 255
DEVICE_FIELD_TYPES = ("int", "float", "bool", "string")


class DeviceService(BasicCrudService):
    # The speakers a user saved, of the ones the modules with the output capability find, each with the radio it sounds.
    # A speaker that is found and not saved has no row. Which ones are connected now is not here: the DeviceHub knows it
    WS_KIND = "devices"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=DeviceRepository(session))

    async def find_device(self, module_name: str, device_key: str) -> Device | None:
        return await self.repository.find_by_module_and_key(module_name, device_key)

    async def find_module_devices(self, module_name: str) -> list[Device]:
        return await self.repository.find_by_module(module_name)

    async def find_radio_devices(self, radio_id: int) -> list[Device]:
        return await self.repository.find_by_radio_id(radio_id)

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        await self.check_devices_exist(items)
        module_names_by_id = await self.find_module_names_by_id(items)
        for item in items:
            self.check_volume(item)
            self.check_label(item)
            self.check_options(item, module_names_by_id)
            self.check_radio_value(item)
        await self.check_radios_exist(items)

    async def check_devices_exist(self, items: list[dict[str, Any]]) -> None:
        ids = []
        for item in items:
            if "id" in item:
                ids.append(item["id"])
        found_ids = []
        for model in await self.repository.find_models_by_ids(ids):
            found_ids.append(model.id)
        for device_id in ids:
            if device_id not in found_ids:
                raise NotFoundError(f"Device {device_id} does not exist")

    def check_volume(self, item: dict[str, Any]) -> None:
        if "volume" not in item or item["volume"] is None:
            return
        volume = item["volume"]
        if type(volume) is not int or volume < 0 or volume > MAXIMUM_VOLUME:
            raise InvalidInputError(f"The volume of a device is a whole number from 0 to {MAXIMUM_VOLUME}")

    async def find_module_names_by_id(self, items: list[dict[str, Any]]) -> dict[int, str]:
        # The module of each saved row that gets options: its fields say what they can be
        ids = []
        for item in items:
            if "id" in item and "options" in item:
                ids.append(item["id"])
        module_names_by_id = {}
        for model in await self.repository.find_models_by_ids(ids):
            module_names_by_id[model.id] = model.module
        return module_names_by_id

    def check_label(self, item: dict[str, Any]) -> None:
        # A blank label is none
        if "label" not in item or item["label"] is None:
            return
        label = item["label"]
        if type(label) is not str:
            raise InvalidInputError("The label of a device is a text, or null")
        label = label.strip()
        if len(label) > MAXIMUM_LABEL_LENGTH:
            raise InvalidInputError(f"The label of a device has {MAXIMUM_LABEL_LENGTH} characters at most")
        if label == "":
            item["label"] = None
        else:
            item["label"] = label

    def check_options(self, item: dict[str, Any], module_names_by_id: dict[int, str]) -> None:
        if "options" not in item:
            if "id" not in item:
                item["options"] = {}
            return
        options = item["options"]
        if type(options) is not dict:
            raise InvalidInputError("The options of a device are an object")
        if "id" in item:
            module_name = module_names_by_id[item["id"]]
        else:
            module_name = item["module"]
        fields_by_key = self.find_device_fields_by_key(module_name)
        for key, value in options.items():
            if key not in fields_by_key:
                raise InvalidInputError(f"The option '{key}' is not declared by the module {module_name}")
            self.check_option_value(key, value, fields_by_key[key])

    def find_device_fields_by_key(self, module_name: str) -> dict[str, dict[str, Any]]:
        loaded = get_module_registry().modules_by_name.get(module_name)
        if loaded is None or loaded.instance is None:
            raise InvalidInputError(f"The module {module_name} is not loaded, so the options of its devices cannot be saved")
        fields_by_key = {}
        for field in loaded.instance.list_device_fields():
            if field["type"] not in DEVICE_FIELD_TYPES:
                raise ValueError(
                    f"The device field {field['key']} of the module {module_name} has the type {field['type']}, "
                    f"which is not one of {', '.join(DEVICE_FIELD_TYPES)}"
                )
            fields_by_key[field["key"]] = field
        return fields_by_key

    def check_option_value(self, key: str, value: Any, field: dict[str, Any]) -> None:
        # A null is not set: only a required field refuses it
        if value is None:
            if field["required"]:
                raise InvalidInputError(f"The option '{key}' of a device is required")
            return
        self.check_option_type(key, value, field["type"])
        if field["choices"] is not None and value not in field["choices"]:
            raise InvalidInputError(f"The option '{key}' of a device is one of {field['choices']}")
        if field["type"] in ("int", "float"):
            self.check_option_limits(key, value, field)

    def check_option_type(self, key: str, value: Any, field_type: str) -> None:
        # A bool is not a number, though Python says it is
        if field_type == "int" and type(value) is not int:
            raise InvalidInputError(f"The option '{key}' of a device is a whole number")
        if field_type == "float" and type(value) is not int and type(value) is not float:
            raise InvalidInputError(f"The option '{key}' of a device is a number")
        if field_type == "bool" and type(value) is not bool:
            raise InvalidInputError(f"The option '{key}' of a device is true or false")
        if field_type == "string" and type(value) is not str:
            raise InvalidInputError(f"The option '{key}' of a device is a text")

    def check_option_limits(self, key: str, value: int | float, field: dict[str, Any]) -> None:
        if field["minimum"] is not None and value < field["minimum"]:
            raise InvalidInputError(f"The option '{key}' of a device is {field['minimum']} at least")
        if field["maximum"] is not None and value > field["maximum"]:
            raise InvalidInputError(f"The option '{key}' of a device is {field['maximum']} at most")

    def check_radio_value(self, item: dict[str, Any]) -> None:
        radio_id = item.get("radio_id")
        if radio_id is not None and type(radio_id) is not int:
            raise InvalidInputError("The radio of a device is the id of a radio, or null")

    async def check_radios_exist(self, items: list[dict[str, Any]]) -> None:
        radio_ids = []
        for item in items:
            radio_id = item.get("radio_id")
            if radio_id is not None and radio_id not in radio_ids:
                radio_ids.append(radio_id)
        if not radio_ids:
            return
        found_ids = []
        for radio in await RadioService(self.session).find_plain_by_ids(radio_ids):
            found_ids.append(radio.id)
        missing_ids = []
        for radio_id in radio_ids:
            if radio_id not in found_ids:
                missing_ids.append(radio_id)
        if missing_ids:
            raise NotFoundError(f"Radios {missing_ids} do not exist")
