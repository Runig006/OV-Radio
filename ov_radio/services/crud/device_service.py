from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.device import Device
from ov_radio.repositories.device_repository import DeviceRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.radio_service import RadioService

MAXIMUM_VOLUME = 100
MAXIMUM_OUTPUT_DELAY_MS = 5000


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
        for item in items:
            self.check_volume(item)
            self.check_output_delay(item)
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

    def check_output_delay(self, item: dict[str, Any]) -> None:
        if "output_delay_ms" not in item or item["output_delay_ms"] is None:
            return
        output_delay_ms = item["output_delay_ms"]
        if type(output_delay_ms) is not int or output_delay_ms < 0 or output_delay_ms > MAXIMUM_OUTPUT_DELAY_MS:
            raise InvalidInputError(
                f"The output delay of a device is a whole number of milliseconds from 0 to {MAXIMUM_OUTPUT_DELAY_MS}"
            )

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
