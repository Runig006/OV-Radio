import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends

from ov_radio.config import get_settings
from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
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
        cursor: int | None = Body(default=None, ge=0, embed=True),
        limit: int = Body(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, embed=True),
    ) -> dict[str, Any]:
        # A stretch of the entries of a file, newest first, before the cursor; next_cursor is None at the start of the file
        reader = LogReader(Path(get_settings().logs_dir))
        entries, next_cursor = await asyncio.to_thread(reader.read_entries, file, level, search, cursor, limit)
        return {
            "items": entries,
            "next_cursor": next_cursor,
        }

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/files", self.list_files, methods=["QUERY"], name="files")
        router.add_api_route("/scroll", self.scroll, methods=["QUERY"], name="scroll")
        return router
