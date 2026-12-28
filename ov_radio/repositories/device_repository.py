from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.device import Device
from ov_radio.repositories.basic_repository import BasicRepository


class DeviceRepository(BasicRepository):
    DEFAULT_SORT: str = "name"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Device)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "module":
            return Device.module == value
        if name == "radio_id":
            # A null one is the speakers in no radio
            if value is None:
                return Device.radio_id.is_(None)
            return Device.radio_id == value
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            # The name that is shown: the label of the speaker, or its own name while it has none. Never null, like name
            return func.coalesce(Device.label, Device.name)
        return super().build_sort(name, filters)

    async def find_by_module_and_key(self, module_name: str, device_key: str) -> Device | None:
        statement = select(Device)
        statement = statement.where(Device.module == module_name)
        statement = statement.where(Device.device_key == device_key)
        return await self.session.scalar(statement)

    async def find_by_module(self, module_name: str) -> list[Device]:
        statement = select(Device)
        statement = statement.where(Device.module == module_name)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_by_radio_id(self, radio_id: int) -> list[Device]:
        statement = select(Device)
        statement = statement.where(Device.radio_id == radio_id)
        statement = statement.order_by(Device.id)
        result = await self.session.scalars(statement)
        return list(result.all())
