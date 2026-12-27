import logging
from datetime import timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.meta_flow import MetaFlow
from ov_radio.modules.pipelines.payloads.meta_payload import MetaPayload
from ov_radio.modules.pipelines.results.meta_result import MetaResult
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

logger = logging.getLogger(__name__)


class MetaWorker(BasicPipelineWorker):
    # Database to meta to database: each work is a pack of songs and the modules to run on them, and it gives back the
    # songs that failed in each module. Those come back as new works of their own, without parent, for the modules they
    # failed in and the ones that require the ids of those
    WORK_TYPES = (WorkType.META,)
    NAME = "meta"
    MAX_ATTEMPTS_KEY = "meta.max_attempts"
    PARALLEL_KEY = "meta.parallel_works"
    PAUSED_KEY = "meta.is_paused"

    async def register_meta_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.MAX_ATTEMPTS_KEY, "int", 5, {"min": 1})
        await setting_service.register(self.PARALLEL_KEY, "int", 1, {"min": 1})
        await setting_service.register(self.PAUSED_KEY, "bool", False, {"is_hidden": True})

    async def queue_songs(self, song_ids: list[int], module_names: list[str]) -> None:
        # The meta asked for on its own: every call makes its own works, one per stretch of the pack size. Meta uses no
        # account, so the works are nobody's
        if not song_ids:
            return

        async with session_factory() as session:
            pack_size = await SettingService(session).get_value("downloads.pack_size")
            items = []
            for start in range(0, len(song_ids), pack_size):
                payload = MetaPayload(
                    song_ids=song_ids[start:start + pack_size],
                    modules=module_names,
                )
                item = {
                    "type": WorkType.META,
                    "payload": payload.to_payload(),
                    "run_at": utc_now(),
                }
                items.append(item)
            await WorkService(session).save(items)
        self.wake_worker()

    async def run_due_work(self, work: Work) -> MetaResult:
        meta_flow = MetaFlow(session_factory, get_module_registry())
        return await meta_flow.process_songs(work)

    async def build_next_works(self, session: AsyncSession, work: Work,
                               result_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
        # The retries of the songs that failed: an attempt more than the work, due after the delay of that attempt. Out
        # of attempts they are dropped with an error. A work that failed for good gave back no songs
        if result_payload is None:
            return []
        failed = MetaResult.from_payload(result_payload).failed
        module_names = MetaPayload.from_payload(work.payload).modules
        retries = MetaFlow(session_factory, get_module_registry()).list_retries(module_names, failed)
        attempts = work.attempts + 1
        max_attempts = await SettingService(session).get_value(self.MAX_ATTEMPTS_KEY)
        items = []
        for retry in retries:
            if attempts >= max_attempts:
                logger.error(f"Meta work {work.id} songs {retry['song_ids']} of modules {retry['modules']} dropped "
                             f"after {attempts} attempts: {retry['last_error']}")
                continue
            payload = MetaPayload(
                song_ids=retry["song_ids"],
                modules=retry["modules"],
            )
            item = {
                "type": WorkType.META,
                "payload": payload.to_payload(),
                "attempts": attempts,
                "last_error": retry["last_error"],
                "run_at": utc_now() + timedelta(seconds=self.compute_retry_delay_seconds(attempts)),
            }
            items.append(item)
        return items


@lru_cache
def get_meta_worker() -> MetaWorker:
    return MetaWorker()
