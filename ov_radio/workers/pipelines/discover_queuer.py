from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import SEED_ORIGINS, RadioSongOrigin
from ov_radio.models.work import WorkType
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.pipelines.work_user import find_work_user_id

# The works of the discover of a radio: while one of them waits or runs, the radio is discovering
DISCOVER_WORK_TYPES = (WorkType.SUGGEST, WorkType.FIND_SONG)


class DiscoverQueuer:
    # Queues the discover of a radio, for the route of the manual one and for the automatic one. Its target is fixed here,
    # so a retry of the work continues instead of starting over; while a suggest or a find of the radio waits or runs
    # another is not queued

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def queue_discover(self, radio_id: int, count: int, account_user_id: int | None, user_id: int | None) -> bool:
        # False when the radio is discovering already. The modules that suggest are asked with the accounts of
        # account_user_id, none when it is None; the work is made for user_id
        radio_service = RadioService(self.session)
        work_service = WorkService(self.session)
        for work in await work_service.find_works_by_radio_ids([radio_id]):
            if work.type in DISCOVER_WORK_TYPES:
                return False
        if await radio_service.count_songs(radio_id, list(SEED_ORIGINS)) == 0:
            raise InvalidInputError("The radio has no songs of its own to discover from: add songs or a source first")
        if not get_module_registry().get_running_modules_with(ModuleCapability.SUGGEST):
            raise InvalidInputError("No running module suggests songs")
        discovered_count = await radio_service.count_songs(radio_id, [RadioSongOrigin.DISCOVERED])
        payload = {
            "radio_id": radio_id,
            "target": discovered_count + count,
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
