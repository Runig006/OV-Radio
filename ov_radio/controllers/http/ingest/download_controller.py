from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.base import utc_now
from ov_radio.models.user import Permission, User
from ov_radio.models.work import WorkType
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.work_user import find_work_user_id
from ov_radio.workers.pipelines.download_worker import get_download_worker


class DownloadController(HttpController):
    PREFIX: str = "downloads"

    async def list_download_types(self) -> list[dict[str, Any]]:
        return get_module_registry().list_download_types()

    async def queue_download(
        self,
        type: str = Body(embed=True),
        ref: dict[str, Any] = Body(embed=True),
        hint: dict[str, Any] | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The module of the type checks the ref first: a wrong one is a 422 now, not a failed work later. The hint comes
        # with a source the Finder found: what its finder believes the song is
        get_module_registry().check_source_ref(type, ref)

        # The same download waiting or running is not queued twice
        payload = {
            "type": type,
            "ref": ref,
        }
        if hint is not None:
            payload["hint"] = self.read_hint(hint).to_payload()
        work_service = WorkService(session)
        if await work_service.find_download_work(WorkType.DOWNLOAD, payload) is not None:
            return {"queued": False}

        item = {
            "type": WorkType.DOWNLOAD,
            "user_id": await find_work_user_id(session, user.id),
            "payload": payload,
            "run_at": utc_now(),
        }
        await work_service.save([item])
        get_download_worker().wake_worker()
        return {"queued": True}

    def read_hint(self, hint: dict[str, Any]) -> SongHint:
        try:
            return SongHint.from_payload(hint)
        except (KeyError, TypeError) as error:
            raise InvalidInputError(f"The hint of the download is not a song hint: {error}") from error

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_ADD))],
        )
        router.add_api_route("/types", self.list_download_types, methods=["QUERY"], name="types")
        router.add_api_route("/add", self.queue_download, methods=["POST"], status_code=202, name="add")
        return router
