from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.system.cleaner_worker import get_cleaner_worker


class WorkController(HttpController):
    PREFIX: str = "works"

    def list_workers(self) -> list[BasicPipelineWorker]:
        # The pipeline workers, the ones the status and the pause know
        return [
            get_download_worker(),
            get_meta_worker(),
            get_discover_worker(),
            get_suggest_worker(),
            get_find_worker(),
        ]

    def find_worker(self, name: str) -> BasicPipelineWorker:
        found = None
        for worker in self.list_workers():
            if worker.NAME == name:
                found = worker
        if found is None:
            raise NotFoundError(f"Unknown worker {name}")
        return found

    async def clean_works(self) -> dict[str, Any]:
        # The songs of the flow running now are left alone
        failed = await get_download_worker().clean_downloading_songs(skip_active=True)
        return {"failed": failed}

    async def run_cleaner(self) -> dict[str, Any]:
        # A pass of the cleaner now, in the background: started is false while one runs, which already does it
        return {"started": get_cleaner_worker().request_pass()}

    async def get_status(self, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        # What every worker runs and what waits; the front reads it again on every "works" message of the WS
        return await WorkerStatusService(session).build_status(self.list_workers())

    async def switch_pause(self, worker: str = Body(), is_paused: bool = Body()) -> dict[str, Any]:
        # A paused worker stops its running works at once and starts nothing until it is resumed
        found = self.find_worker(worker)
        if is_paused:
            await found.pause_worker()
        else:
            await found.resume_worker()
        return {
            "name": found.NAME,
            "is_paused": found.is_paused,
        }

    async def unblock_module(
        self,
        module: str = Body(),
        account_id: int | None = Body(),
    ) -> dict[str, Any]:
        # The block of an account of a module goes away at once (account_id null for the calls without account): its next
        # download is a probe and the works that wait for it are due now
        blocks = get_module_registry().blocks
        if blocks.find_block(module, account_id) is None:
            raise NotFoundError(f"Module {module} is not blocked")
        blocks.reset_account_block(module, account_id)
        await get_download_worker().release_blocked_works()
        return {
            "module": module,
            "account_id": account_id,
        }

    def build_router(self) -> APIRouter:
        # The workers are for who manages the users; the pass of the cleaner is asked for from the settings page
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        manage = [Depends(require_permission(Permission.USERS_MANAGE))]
        settings = [Depends(require_permission(Permission.SETTINGS_MANAGE))]
        router.add_api_route("/status", self.get_status, methods=["QUERY"], name="status", dependencies=manage)
        router.add_api_route("/clean", self.clean_works, methods=["POST"], name="clean", dependencies=manage)
        router.add_api_route("/pause", self.switch_pause, methods=["POST"], name="pause", dependencies=manage)
        router.add_api_route("/unblock", self.unblock_module, methods=["POST"], name="unblock", dependencies=manage)
        router.add_api_route("/cleaner", self.run_cleaner, methods=["POST"], status_code=202, name="cleaner",
                             dependencies=settings)
        return router
