from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ov_radio.config import get_settings
from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.logs.log_reader import LogReader
from ov_radio.memory_models.log_entry import LogEntry
from ov_radio.memory_models.log_file import LogFile
from ov_radio.models.user import Permission

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000


class LogController(HttpController):
    PREFIX: str = "logs"

    # region Serialization

    def serialize_file(self, log_file: LogFile) -> dict[str, Any]:
        return {
            "name": log_file.name,
            "module": log_file.module,
            "size": log_file.size,
            "modified_at": log_file.modified_at.isoformat(),
        }

    def serialize_entry(self, entry: LogEntry) -> dict[str, Any]:
        return {
            "time": entry.time.isoformat(),
            "level": entry.level,
            "logger": entry.logger,
            "message": entry.message,
        }

    # endregion

    # region Endpoints

    async def list_files(self) -> list[dict[str, Any]]:
        reader = LogReader(Path(get_settings().logs_dir))
        files: list[dict[str, Any]] = []
        for log_file in reader.files():
            files.append(self.serialize_file(log_file))
        return files

    async def scroll(
        self,
        file: str = Body(embed=True),
        level: str | None = Body(default=None, embed=True),
        search: str | None = Body(default=None, embed=True),
        offset: int = Body(default=0, ge=0, embed=True),
        limit: int = Body(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, embed=True),
    ) -> dict[str, Any]:
        # A stretch of the entries of a file, newest first; an unknown level is a ValueError, which is a 422
        reader = LogReader(Path(get_settings().logs_dir))
        log_file = reader.find(file)
        if log_file is None:
            raise HTTPException(status_code=404, detail=f"Log file {file} does not exist")
        entries = reader.entries(log_file, level, search)
        data: list[dict[str, Any]] = []
        for entry in entries[offset : offset + limit]:
            data.append(self.serialize_entry(entry))
        return {"data": data, "meta": {"offset": offset, "limit": limit, "total": len(entries)}}

    # endregion

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/files", self.list_files, methods=["QUERY"], name="files")
        router.add_api_route("/scroll", self.scroll, methods=["QUERY"], name="scroll")
        return router
