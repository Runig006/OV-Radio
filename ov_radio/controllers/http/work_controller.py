from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.models.user import Permission
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class WorkController(HttpController):
    PREFIX: str = "works"

    async def clean_works(self) -> dict[str, Any]:
        # The songs of the flow running now are left alone
        failed = await get_download_worker().clean_downloading_songs(skip_active=True)
        return {"failed": failed}

    async def get_status(self, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        # What every worker runs and what waits; the front reads it again on every "works" message of the WS
        workers = [get_download_worker(), get_meta_worker()]
        return await WorkerStatusService(session).build_status(workers)

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/status", self.get_status, methods=["QUERY"], name="status")
        router.add_api_route("/clean", self.clean_works, methods=["POST"], name="clean")
        return router
