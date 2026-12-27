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
from ov_radio.modules.pipelines.payloads.add_discover_payload import AddDiscoverPayload
from ov_radio.modules.pipelines.payloads.find_payload import FindPayload
from ov_radio.modules.pipelines.results.add_discover_result import AddDiscoverResult
from ov_radio.modules.pipelines.results.find_result import FindResult
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker


class DiscoverWorker(BasicPipelineWorker):
    # The discovers of the radios, by hand and automatic: each one adds songs to the end of the queue of its radio
    # through its suggest, its finds and its imports. A radio discovers while its discover, or a work under it, waits
    # for its time or runs; meanwhile another one is not queued, and the radio shows the songs the discover looks for
    # or imports as ghosts. A parked work does not count: it may wait for its module for ever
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
                             suggest_account_user_id: int | None, account_user_id: int | None) -> bool:
        # False when the radio is discovering already. Only the module of that name suggests, the default one when it is
        # None, and one that is off is refused. The suggest gets the own accounts of suggest_account_user_id, the finds
        # and the imports the ones of account_user_id, none when it is None. The works of the table are locked from the
        # look to the save, so two calls never queue two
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
            payload = AddDiscoverPayload(
                radio_id=radio_id,
                count=count,
                module=module_name,
                suggest_account_user_id=suggest_account_user_id,
                account_user_id=account_user_id,
            )
            item = {
                "type": WorkType.ADD_DISCOVER,
                "payload": payload.to_payload(),
                "run_at": utc_now(),
            }
            await WorkService(session).save([item])
        get_ws_hub().publish_change("radios", [radio_id], [])
        self.wake_worker()
        return True

    async def find_discover_states(self, session: AsyncSession, radio_ids: list[int]) -> dict[int, list[SongHint]]:
        # The radios that discover, each with its ghosts. A discover counts while it, or an open work under it, waits
        # for its time or runs; when everything open under it is parked it does not, so a module that is switched off
        # never stops its radio from discovering again. The works are read level by level, one read per level
        work_service = WorkService(session)
        discovers = await work_service.find_open_works_by_radio_ids(WorkType.ADD_DISCOVER, radio_ids)
        discover_id_by_work_id = {}
        children_by_discover_id = {}
        counting_ids = set()
        level_ids = []
        for discover in discovers:
            discover_id_by_work_id[discover.id] = discover.id
            children_by_discover_id[discover.id] = []
            level_ids.append(discover.id)
            if self.is_waiting_or_running(discover):
                counting_ids.add(discover.id)
        while level_ids:
            next_level_ids = []
            for child in await work_service.find_child_works(level_ids):
                discover_id = discover_id_by_work_id[child.parent_id]
                if child.parent_id == discover_id:
                    children_by_discover_id[discover_id].append(child)
                if child.ended_at is not None:
                    continue
                discover_id_by_work_id[child.id] = discover_id
                next_level_ids.append(child.id)
                if self.is_waiting_or_running(child):
                    counting_ids.add(discover_id)
            level_ids = next_level_ids
        hints_by_radio_id: dict[int, list[SongHint]] = {}
        for discover in discovers:
            if discover.id not in counting_ids:
                continue
            payload = AddDiscoverPayload.from_payload(discover.payload)
            if payload.radio_id not in hints_by_radio_id:
                hints_by_radio_id[payload.radio_id] = []
            ghost_hints = self.list_ghost_hints(payload, children_by_discover_id[discover.id])
            hints_by_radio_id[payload.radio_id].extend(ghost_hints)
        return hints_by_radio_id

    def is_waiting_or_running(self, work: Work) -> bool:
        # A work that waits for its children has no time, and a parked one has no time that will come
        return work.run_at is not None and not work.is_parked()

    def list_ghost_hints(self, payload: AddDiscoverPayload, children: list[Work]) -> list[SongHint]:
        # What the radio shows of a discover that counts. Waiting for its finds: the songs of the ones still open or
        # that found a song, count of them at most. Waiting for its imports: the songs of the finds whose songs are
        # being imported, by the keys the queue step kept. Any other step shows nothing
        hints = []
        if payload.step == QUEUE_STEP:
            for child in children:
                if len(hints) >= payload.count:
                    break
                if child.type == WorkType.FIND_SONG and self.is_ghost_find(child):
                    hints.append(FindPayload.from_payload(child.payload).wanted)
        elif payload.step == END_STEP:
            for child in children:
                if child.key in payload.importing_find_keys:
                    hints.append(FindPayload.from_payload(child.payload).wanted)
        return hints

    def is_ghost_find(self, find: Work) -> bool:
        # A find that is still open, or that ended with a song; one that found nothing leaves no ghost
        if find.ended_at is None:
            return True
        if find.result is None:
            return False
        find_result = FindResult.from_payload(find.result)
        return find_result.song_id is not None or find_result.found is not None

    async def run_due_work(self, work: Work) -> ChildWorks | AddDiscoverResult:
        add_discover_flow = AddDiscoverFlow(session_factory, get_module_registry())
        return await add_discover_flow.add_discover(work)

    def announce_work_state(self, work: Work) -> None:
        # The radio says whether it discovers and the songs it looks for
        payload = AddDiscoverPayload.from_payload(work.payload)
        get_ws_hub().publish_change("radios", [payload.radio_id], [])


@lru_cache
def get_discover_worker() -> DiscoverWorker:
    return DiscoverWorker()
