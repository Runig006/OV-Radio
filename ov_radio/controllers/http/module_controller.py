from typing import Any

from fastapi import APIRouter, Depends

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry


class ModuleController(HttpController):
    PREFIX: str = "modules"

    async def list_modules(self) -> list[dict[str, Any]]:
        modules = []
        for loaded in get_module_registry().list_loaded_modules():
            capabilities = []
            source_types = []
            if loaded.instance is not None:
                if loaded.instance.has_download():
                    capabilities.append("download")
                    source_types = list(loaded.instance.SOURCE_TYPES)
                if loaded.instance.has_meta():
                    capabilities.append("meta")
            module = {
                "name": loaded.name,
                "version": loaded.version,
                "state": loaded.state,
                "error": loaded.error,
                "capabilities": capabilities,
                "source_types": source_types,
            }
            modules.append(module)
        return modules

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/list", self.list_modules, methods=["QUERY"], name="list")
        return router
