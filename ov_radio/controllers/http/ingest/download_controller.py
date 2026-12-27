from typing import Any

from fastapi import APIRouter, Body, Depends

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.models.user import Permission, User
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.hint_reader import read_song_hint
from ov_radio.workers.pipelines.download_worker import get_download_worker


class DownloadController(HttpController):
    PREFIX: str = "downloads"

    async def list_download_forms(self) -> list[dict[str, Any]]:
        return get_module_registry().list_download_forms()

    async def queue_download(
        self,
        type: str = Body(embed=True),
        ref: dict[str, Any] = Body(embed=True),
        hint: dict[str, Any] | None = Body(default=None, embed=True),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The modules of the type check the ref first: one that none of them takes is a 422 now, not a failed work later.
        # The hint comes with a source the Finder found: what its finder believes the song is. The download uses the
        # accounts of the user that asks for it, and the same one open already is not queued twice
        get_module_registry().check_source_ref(type, ref)
        source = {
            "type": type,
            "ref": ref,
            "options": {},
        }
        payload_hint = None
        if hint is not None:
            payload_hint = read_song_hint(hint).to_payload()
        return {"queued": await get_download_worker().queue_source(source, payload_hint, user.id)}

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_ADD))],
        )
        router.add_api_route("/forms", self.list_download_forms, methods=["QUERY"], name="forms")
        router.add_api_route("/add", self.queue_download, methods=["POST"], status_code=202, name="add")
        return router
