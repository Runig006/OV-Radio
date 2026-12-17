from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.module_state import ModuleState
from ov_radio.repositories.basic_repository import BasicRepository


class ModuleStateRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=ModuleState)

    async def find_by_names(self, names: list[str]) -> list[ModuleState]:
        statement = select(ModuleState)
        statement = statement.where(ModuleState.name.in_(names))
        statement = statement.order_by(ModuleState.id)
        result = await self.session.scalars(statement)
        return list(result.all())
