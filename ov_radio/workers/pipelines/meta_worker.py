from functools import lru_cache

from ov_radio.database import session_factory
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.pipelines.meta_flow import MetaFlow
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker


class MetaWorker(BasicPipelineWorker):
    # Database to meta to database: runs the meta works one at a time
    WORK_TYPES = (WorkType.META,)
    NAME = "meta"
    MAX_ATTEMPTS_KEY = "meta.max_attempts"

    async def register_meta_settings(self, setting_service: SettingService) -> None:
        await setting_service.register("meta.max_attempts", "int", 5, {"min": 1})

    async def run_due_work(self, work: Work) -> None:
        meta_flow = MetaFlow(session_factory, get_module_registry())
        await meta_flow.process_song_ids(work.payload["song_ids"])
        await self.delete_work(work.id)


@lru_cache
def get_meta_worker() -> MetaWorker:
    return MetaWorker()
