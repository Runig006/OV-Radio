from functools import lru_cache

from ov_radio.database.sessions import session_factory
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.suggest_result import SuggestResult
from ov_radio.modules.pipelines.suggest_flow import SuggestFlow
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker


class SuggestWorker(BasicPipelineWorker):
    # The modules that suggest songs: each work asks one of them for the songs some seeds would like after them
    WORK_TYPES = (WorkType.SUGGEST,)
    NAME = "suggest"
    MAX_ATTEMPTS_KEY = "suggest.max_attempts"
    PARALLEL_KEY = "suggest.parallel_works"
    PAUSED_KEY = "suggest.is_paused"

    async def register_suggest_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.MAX_ATTEMPTS_KEY, "int", 5, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 3, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def run_due_work(self, work: Work) -> SuggestResult:
        suggest_flow = SuggestFlow(session_factory, get_module_registry())
        return await suggest_flow.suggest_songs(work)


@lru_cache
def get_suggest_worker() -> SuggestWorker:
    return SuggestWorker()
