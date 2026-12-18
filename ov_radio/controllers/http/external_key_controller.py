from typing import Any

from fastapi import APIRouter, Depends

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry


class ExternalKeyController(HttpController):
    PREFIX: str = "external-keys"

    async def list_external_keys(self) -> list[dict[str, Any]]:
        keys = []
        for key in get_module_registry().list_external_keys():
            keys.append(key.serialize_external_key())
        return keys

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_VIEW))],
        )
        router.add_api_route("/list", self.list_external_keys, methods=["QUERY"], name="list")
        return router
