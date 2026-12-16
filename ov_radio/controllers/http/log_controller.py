from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends

from ov_radio.config import get_settings
from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.models.user import Permission
from ov_radio.services.logs.log_reader import LogReader

# Entries per stretch
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000


class LogController(HttpController):
    PREFIX: str = "logs"

    async def list_files(self) -> list[dict[str, Any]]:
        return LogReader(Path(get_settings().logs_dir)).files()

    async def scroll(
        self,
        file: str = Body(embed=True),
        level: str | None = Body(default=None, embed=True),
        search: str | None = Body(default=None, embed=True),
        offset: int = Body(default=0, ge=0, embed=True),
        limit: int = Body(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, embed=True),
    ) -> dict[str, Any]:
        # A stretch of the entries of a file, newest first
        entries = LogReader(Path(get_settings().logs_dir)).entries(file, level, search)
        return {"data": entries[offset : offset + limit], "meta": {"offset": offset, "limit": limit, "total": len(entries)}}

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/files", self.list_files, methods=["QUERY"], name="files")
        router.add_api_route("/scroll", self.scroll, methods=["QUERY"], name="scroll")
        return router
