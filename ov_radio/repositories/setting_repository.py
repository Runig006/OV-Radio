from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.setting import Setting
from ov_radio.repositories.basic_repository import BasicRepository


class SettingRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Setting)

    async def find_all_settings(self) -> list[Setting]:
        statement = select(Setting)
        statement = statement.order_by(Setting.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_by_key_prefix(self, prefix: str) -> list[Setting]:
        statement = select(Setting)
        statement = statement.where(Setting.key.startswith(prefix, autoescape=True))
        statement = statement.order_by(Setting.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_by_keys(self, keys: list[str]) -> list[Setting]:
        statement = select(Setting)
        statement = statement.where(Setting.key.in_(keys))
        statement = statement.order_by(Setting.id)
        result = await self.session.scalars(statement)
        return list(result.all())
