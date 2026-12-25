from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import SEED_ORIGINS
from ov_radio.models.work import WorkType
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.pipelines.work_user import find_work_user_id

class DiscoverQueuer:
    # Queues the discover of a radio, for the route of the manual one and for the automatic one. Its target is fixed here,
    # so a retry of the work continues instead of starting over; while a suggest, a find or a download of a discover of the
    # radio waits or runs another is not queued

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def queue_discover(self, radio_id: int, count: int, module_name: str | None, account_user_id: int | None,
                             user_id: int | None) -> bool:
        # False when the radio is discovering already. Only the module of that name suggests, the default one when it is
        # None, and one that is off is refused. It is asked with the accounts of account_user_id, none when it is None; the
        # work is made for user_id
        radio_service = RadioService(self.session)
        work_service = WorkService(self.session)
        for work in await work_service.find_works_by_radio_ids([radio_id]):
            if work.is_discovering_work():
                return False
        if await radio_service.count_songs(radio_id, list(SEED_ORIGINS)) == 0:
            raise InvalidInputError("The radio has no songs of its own to discover from: add songs or a source first")
        registry = get_module_registry()
        if module_name is None:
            module_name = registry.find_default_suggest_name()
        if module_name is None:
            raise InvalidInputError("No module suggests songs")
        if registry.find_running_module_with(module_name, ModuleCapability.SUGGEST) is None:
            raise InvalidInputError(f"{module_name} is not a running module that suggests songs")
        discovered_count = await radio_service.count_discovered_songs(radio_id)
        payload = {
            "radio_id": radio_id,
            "target": discovered_count + count,
            "module": module_name,
            "account_user_id": account_user_id,
        }
        item = {
            "type": WorkType.SUGGEST,
            "user_id": await find_work_user_id(self.session, user_id),
            "radio_id": radio_id,
            "payload": payload,
            "run_at": utc_now(),
        }
        await work_service.save([item])
        get_suggest_worker().wake_worker()
        return True
