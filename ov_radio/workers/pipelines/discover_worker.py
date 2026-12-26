from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import lock_for_save, session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.radio_song import SEED_ORIGINS
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.add_discover_flow import END_STEP, QUEUE_STEP, AddDiscoverFlow
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.results.add_discover_result import AddDiscoverResult
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker


class DiscoverWorker(BasicPipelineWorker):
    # The discovers of the radios, by hand and automatic: each one adds songs to the end of the queue of its radio
    # through its suggest, its finds and its imports. A radio discovers until its discover put its songs in the queue;
    # meanwhile another one is not queued, and while it looks for the songs the radio shows them as ghosts
    WORK_TYPES = (WorkType.ADD_DISCOVER,)
    NAME = "discover"
    MAX_ATTEMPTS_KEY = "discover.max_attempts"
    PARALLEL_KEY = "discover.parallel_works"
    PAUSED_KEY = "discover.is_paused"

    async def register_discover_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.MAX_ATTEMPTS_KEY, "int", 5, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 3, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def queue_discover(self, radio_id: int, count: int, module_name: str | None,
                             account_user_id: int | None) -> bool:
        # False when the radio is discovering already. Only the module of that name suggests, the default one when it is
        # None, and one that is off is refused. The suggest and the finds get the own accounts of account_user_id, none
        # when it is None. The works of the table are locked from the look to the save, so two calls never queue two
        async with session_factory() as session:
            await lock_for_save(session, Work.__tablename__)
            if await self.find_discover_states(session, [radio_id]):
                await session.commit()
                return False
            if await RadioService(session).count_songs(radio_id, list(SEED_ORIGINS)) == 0:
                raise InvalidInputError(
                    "The radio has no songs of its own to discover from: add songs or a source first"
                )
            registry = get_module_registry()
            if module_name is None:
                module_name = registry.find_default_suggest_name()
            if module_name is None:
                raise InvalidInputError("No module suggests songs")
            if registry.find_running_module_with(module_name, ModuleCapability.SUGGEST) is None:
                raise InvalidInputError(f"{module_name} is not a running module that suggests songs")
            item = {
                "type": WorkType.ADD_DISCOVER,
                "payload": {
                    "radio_id": radio_id,
                    "count": count,
                    "module": module_name,
                    "account_user_id": account_user_id,
                },
                "run_at": utc_now(),
            }
            await WorkService(session).save([item])
        get_ws_hub().publish_change("radios", [radio_id], [])
        self.wake_worker()
        return True

    async def find_discover_states(self, session: AsyncSession, radio_ids: list[int]) -> dict[int, list[SongHint]]:
        # The radios that discover, each with the songs its discover looks for while it looks for them, count of them at
        # most; a discover that only waits for its imports does not count, so a download that waits for a module that is
        # switched off never stops its radio from discovering again
        work_service = WorkService(session)
        discovers = []
        for work in await work_service.find_open_works_by_radio_ids(WorkType.ADD_DISCOVER, radio_ids):
            if work.payload.get("step") != END_STEP:
                discovers.append(work)
        hints_by_radio_id: dict[int, list[SongHint]] = {}
        finding_by_id = {}
        for work in discovers:
            hints_by_radio_id[work.payload["radio_id"]] = []
            if work.payload.get("step") == QUEUE_STEP:
                finding_by_id[work.id] = work
        if not finding_by_id:
            return hints_by_radio_id
        for child in await work_service.find_child_works(list(finding_by_id)):
            parent = finding_by_id[child.parent_id]
            hints = hints_by_radio_id[parent.payload["radio_id"]]
            if child.type == WorkType.FIND_SONG and len(hints) < parent.payload["count"]:
                hints.append(SongHint.from_payload(child.payload["wanted"]))
        return hints_by_radio_id

    async def run_due_work(self, work: Work) -> ChildWorks | AddDiscoverResult:
        add_discover_flow = AddDiscoverFlow(session_factory, get_module_registry())
        return await add_discover_flow.add_discover(work)

    def announce_work_state(self, work: Work) -> None:
        # The radio says whether it discovers and the songs it looks for
        get_ws_hub().publish_change("radios", [work.payload["radio_id"]], [])


@lru_cache
def get_discover_worker() -> DiscoverWorker:
    return DiscoverWorker()
