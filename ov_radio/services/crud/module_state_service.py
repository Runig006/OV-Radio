from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.repositories.module_state_repository import ModuleStateRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class ModuleStateService(BasicCrudService):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ModuleStateRepository(session))

    async def find_enabled_by_name(self, names: list[str]) -> dict[str, bool]:
        # Every name says whether its module is on; one that was never switched is
        enabled_by_name = {}
        for name in names:
            enabled_by_name[name] = True
        for state in await self.repository.find_by_names(names):
            enabled_by_name[state.name] = state.is_enabled
        return enabled_by_name

    async def save_switch(self, name: str, is_enabled: bool) -> None:
        found = await self.repository.find_by_names([name])
        item = {
            "name": name,
            "is_enabled": is_enabled,
        }
        if found:
            item = {
                "id": found[0].id,
                "is_enabled": is_enabled,
            }
        await self.save([item])
