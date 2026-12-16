from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.models.base import utc_now
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker


class DownloadController(HttpController):
    PREFIX: str = "downloads"

    async def list_download_types(self) -> list[dict[str, Any]]:
        types = []
        for module in get_module_registry().list_download_modules():
            for source_type in module.SOURCE_TYPES:
                types.append({"type": source_type, "module": module.name})
        return types

    async def queue_download(
        self,
        type: str = Body(embed=True),
        ref: dict[str, Any] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # Only a type that some download module lists is accepted
        known_types = []
        for module in get_module_registry().list_download_modules():
            known_types.extend(module.SOURCE_TYPES)
        if type not in known_types:
            raise HTTPException(status_code=422, detail=f"No module downloads sources of type {type}")

        item = {
            "type": WorkType.DOWNLOAD,
            "payload": {"type": type, "ref": ref},
            "run_at": utc_now(),
        }
        await WorkService(session).save([item])
        get_download_worker().wake_worker()
        return {"queued": True}

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.PLAYLISTS_MANAGE))],
        )
        router.add_api_route("/types", self.list_download_types, methods=["QUERY"], name="types")
        router.add_api_route("/add", self.queue_download, methods=["POST"], status_code=202, name="add")
        return router
