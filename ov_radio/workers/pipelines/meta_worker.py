import logging
from datetime import timedelta
from functools import lru_cache

from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.meta_flow import MetaFlow
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.work_user import find_work_user_id
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

logger = logging.getLogger(__name__)


class MetaWorker(BasicPipelineWorker):
    # Database to meta to database: each work is a pack of songs and the modules to run on them. Its failed songs come
    # back as new works, for the modules that failed and the ones after them
    WORK_TYPES = (WorkType.META,)
    NAME = "meta"
    MAX_ATTEMPTS_KEY = "meta.max_attempts"
    PARALLEL_KEY = "meta.parallel_works"
    PAUSED_KEY = "meta.is_paused"

    async def register_meta_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.MAX_ATTEMPTS_KEY, "int", 5, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 1, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def queue_songs(self, song_ids: list[int], module_names: list[str], user_id: int | None) -> None:
        # The one way to ask for meta: every call makes its own works, one per stretch of the pack size, for the user that
        # asked for the songs
        if not song_ids:
            return

        async with session_factory() as session:
            pack_size = await SettingService(session).get_value("downloads.pack_size")
            work_user_id = await find_work_user_id(session, user_id)
            items = []
            for start in range(0, len(song_ids), pack_size):
                item = {
                    "type": WorkType.META,
                    "user_id": work_user_id,
                    "payload": {
                        "song_ids": song_ids[start:start + pack_size],
                        "modules": module_names,
                    },
                    "run_at": utc_now(),
                }
                items.append(item)
            await WorkService(session).save(items)
        self.wake_worker()

    async def run_due_work(self, work: Work) -> None:
        meta_flow = MetaFlow(session_factory, get_module_registry())
        retries = await meta_flow.process_song_ids(work.payload["song_ids"], work.payload["modules"])
        await self.save_retries(work, retries)
        await self.delete_work(work.id)

    async def save_retries(self, work: Work, retries: list[dict]) -> None:
        attempts = work.attempts + 1
        max_attempts = await self.read_setting(self.MAX_ATTEMPTS_KEY)
        async with session_factory() as session:
            work_user_id = await find_work_user_id(session, work.user_id)
        items = []
        for retry in retries:
            if attempts >= max_attempts:
                logger.error(f"Meta work {work.id} songs {retry['song_ids']} of modules {retry['modules']} dropped "
                             f"after {attempts} attempts: {retry['last_error']}")
                continue
            item = {
                "type": WorkType.META,
                "user_id": work_user_id,
                "payload": {
                    "song_ids": retry["song_ids"],
                    "modules": retry["modules"],
                },
                "attempts": attempts,
                "last_error": retry["last_error"],
                "run_at": utc_now() + timedelta(seconds=self.compute_retry_delay_seconds(attempts)),
            }
            items.append(item)
        if items:
            async with session_factory() as session:
                await WorkService(session).save(items)


@lru_cache
def get_meta_worker() -> MetaWorker:
    return MetaWorker()
