from functools import lru_cache

from ov_radio.database import session_factory
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.find_flow import FindFlow
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker


class FindWorker(BasicPipelineWorker):
    # The modules that find songs, for the autodiscover of the radios: each work finds one wanted song and adds it to the end
    # of the queue of its radio
    WORK_TYPES = (WorkType.FIND_SONG,)
    NAME = "find"
    MAX_ATTEMPTS_KEY = "find.max_attempts"
    PARALLEL_KEY = "find.parallel_works"
    PAUSED_KEY = "find.is_paused"

    async def register_find_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("radios.song_hours", "int", 24, {"min": 1})
        await setting_service.register(self.MAX_ATTEMPTS_KEY, "int", 5, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 3, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def run_due_work(self, work: Work) -> None:
        find_flow = FindFlow(session_factory, get_module_registry())
        await find_flow.find_radio_song(work)
        await self.delete_work(work.id)


@lru_cache
def get_find_worker() -> FindWorker:
    return FindWorker()
