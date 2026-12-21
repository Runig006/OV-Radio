import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from ov_radio.config import get_settings
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.services.uploads.upload_conflict_error import UploadConflictError


class UploadStore:
    # Files on their way from the browser: <id> holds the bytes and <id>.json its name and size. The offset of an upload is
    # the size of its file, so it is right whatever happened to the last request

    def __init__(self, folder: Path, max_age: timedelta) -> None:
        self.folder = folder
        self.max_age = max_age
        self.lock = asyncio.Lock()
        self.writers: dict[str, object] = {}

    async def create_upload(self, file_name: str, size: int) -> str:
        await asyncio.to_thread(self.folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(self.remove_old_uploads)
        upload_id = uuid.uuid4().hex
        metadata = {
            "file_name": file_name,
            "size": size,
        }
        await asyncio.to_thread(self.write_new_upload, upload_id, metadata)
        return upload_id

    def write_new_upload(self, upload_id: str, metadata: dict[str, Any]) -> None:
        self.get_json_path(upload_id).write_text(json.dumps(metadata), encoding="utf-8")
        self.get_path(upload_id).touch()

    def read_upload(self, upload_id: str) -> dict[str, Any]:
        json_path = self.get_json_path(upload_id)
        if not json_path.exists():
            raise NotFoundError(f"Upload {upload_id} does not exist")
        return json.loads(json_path.read_text(encoding="utf-8"))

    def get_path(self, upload_id: str) -> Path:
        self.check_upload_id(upload_id)
        return self.folder / upload_id

    def get_json_path(self, upload_id: str) -> Path:
        self.check_upload_id(upload_id)
        return self.folder / f"{upload_id}.json"

    def get_offset(self, upload_id: str) -> int:
        path = self.get_path(upload_id)
        if not path.exists():
            raise NotFoundError(f"Upload {upload_id} does not exist")
        return path.stat().st_size

    async def append_stream(self, upload_id: str, offset: int, stream: AsyncIterator[bytes]) -> int:
        # Under the lock: the offset is checked, then this request is the writer of the upload
        writer = object()
        async with self.lock:
            current_offset = await asyncio.to_thread(self.get_offset, upload_id)
            if offset != current_offset:
                raise UploadConflictError(f"Upload {upload_id} is at offset {current_offset}, not {offset}")
            upload = await asyncio.to_thread(self.read_upload, upload_id)

            # The newest request takes the upload over: one left hanging by a lost connection stops at its next chunk
            self.writers[upload_id] = writer
        size = upload["size"]

        async for chunk in stream:
            if len(chunk) == 0:
                continue
            async with self.lock:
                if self.writers.get(upload_id) is not writer:
                    raise UploadConflictError(f"Upload {upload_id} was taken over by another request")
                if offset + len(chunk) > size:
                    raise InvalidInputError("The upload is bigger than its declared size")
                await asyncio.to_thread(self.append_bytes, upload_id, chunk)
                offset = offset + len(chunk)
        return offset

    def append_bytes(self, upload_id: str, chunk: bytes) -> None:
        with self.get_path(upload_id).open("ab") as file:
            file.write(chunk)

    def find_finished_upload(self, upload_id: str) -> dict[str, Any]:
        upload = self.read_upload(upload_id)
        if self.get_offset(upload_id) != upload["size"]:
            raise InvalidInputError(f"Upload {upload_id} is not finished")
        return upload

    def delete_upload(self, upload_id: str) -> None:
        self.get_path(upload_id).unlink(missing_ok=True)
        self.get_json_path(upload_id).unlink(missing_ok=True)
        self.writers.pop(upload_id, None)

    def remove_old_uploads(self) -> None:
        oldest_time = time.time() - self.max_age.total_seconds()
        for path in self.folder.iterdir():
            if path.stat().st_mtime < oldest_time:
                path.unlink(missing_ok=True)

    def check_upload_id(self, upload_id: str) -> None:
        # Ids come from outside: only the 32 hex characters of uuid4 build a path
        if re.fullmatch(r"[0-9a-f]{32}", upload_id) is None:
            raise NotFoundError(f"Upload {upload_id} does not exist")


@lru_cache
def get_upload_store() -> UploadStore:
    settings = get_settings()
    folder = Path(settings.work_dir) / "uploads"
    return UploadStore(folder, timedelta(hours=settings.staging_max_age_hours))
