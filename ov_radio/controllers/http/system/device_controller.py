from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.device_service import DeviceService
from ov_radio.services.radios.device_hub import get_device_hub


class DeviceController(BasicCrudController):
    # The speakers of the modules with the output capability: the ones the modules find now and nobody saved, and the
    # saved ones, each with whether it is connected now. A new row is always a speaker that is found now, with the name it
    # gives itself. Deleting one takes it out of its radio, and it is found again while it is in the network
    PREFIX: str = "devices"
    SERVICE_CLASS: type[BasicCrudService] = DeviceService

    VIEW_PERMISSION: Permission = Permission.SETTINGS_MANAGE
    MANAGE_PERMISSION: Permission = Permission.SETTINGS_MANAGE

    SAVE_FIELDS: frozenset[str] = frozenset({
        "radio_id",
        "volume",
        "label",
        "options",
    })

    async def list_found_devices(
        self,
        module_name: str = Body(alias="module", embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # The speakers a module finds now and nobody saved, by name
        saved_keys = []
        for device in await DeviceService(session).find_module_devices(module_name):
            saved_keys.append(device.device_key)
        result = []
        for found in get_device_hub().list_found_devices(module_name):
            if found["device_key"] not in saved_keys:
                result.append(found)
        return result

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # The radios the speakers were in and the ones they are in now are woken after the save, the first ones first, so
        # a speaker that moves is out of the old radio before it is in the new one
        service = DeviceService(session)
        ids = []
        checked_items = []
        for item in items:
            if "id" in item:
                self.check_save_fields(item)
                ids.append(item["id"])
                checked_items.append(item)
            else:
                checked_items.append(self.build_new_item(item))
        radio_ids = []
        for device in await service.find_by_ids(ids):
            self.add_radio_id(radio_ids, device)
        models = await service.save(checked_items)
        for device in models:
            self.add_radio_id(radio_ids, device)
        self.wake_radios(radio_ids)
        return self.serialize_models(models)

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        # The radios the speakers were in are woken after the delete, so the speakers stop
        service = DeviceService(session)
        radio_ids = []
        for device in await service.find_by_ids(ids):
            self.add_radio_id(radio_ids, device)
        await service.delete(ids)
        self.wake_radios(radio_ids)

    def build_new_item(self, item: dict[str, Any]) -> dict[str, Any]:
        # {module, device_key} of a speaker that is found now, with what a user decides of it
        values = dict(item)
        module_name = values.pop("module", None)
        device_key = values.pop("device_key", None)
        if not isinstance(module_name, str) or not isinstance(device_key, str):
            raise InvalidInputError("A new device needs its module and its device_key")
        self.check_save_fields(values)
        values["module"] = module_name
        values["device_key"] = device_key
        values["name"] = get_device_hub().read_found_name(module_name, device_key)
        return values

    def wake_radios(self, radio_ids: list[int]) -> None:
        hub = get_device_hub()
        for radio_id in radio_ids:
            hub.wake_radio(radio_id)

    def add_radio_id(self, radio_ids: list[int], device: Entity) -> None:
        if device.radio_id is not None and device.radio_id not in radio_ids:
            radio_ids.append(device.radio_id)

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        values = super().serialize_model(model)
        values["is_connected"] = get_device_hub().is_device_connected(model.module, model.device_key)
        values["state"] = get_device_hub().read_device_state(model.module, model.device_key)
        return values

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        router.add_api_route("/found", self.list_found_devices, methods=["QUERY"], name="found", dependencies=view)
        return router
