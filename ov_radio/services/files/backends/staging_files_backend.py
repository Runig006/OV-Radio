import asyncio
import uuid
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import AsyncIterator

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.services.files.backends.base_backend import BaseBackend
from ov_radio.services.files.backends.stored_file import StoredFile


class StagingFilesBackend:
    # Wraps a catalog backend for outsiders: same protocol by delegation, plus stage() and cleanup()

    def __init__(self, inner: BaseBackend, name: str, max_size: int, extensions: frozenset[str]) -> None:
        self.inner = inner
        self.name = name
        self.max_size = max_size
        self.extensions = extensions

    async def put(self, local: Path, target: str) -> None:
        # Delegate to the inner backend
        await self.inner.put(local, target)

    async def move(self, source: str, target: str) -> None:
        # Delegate to the inner backend
        await self.inner.move(source, target)

    async def remove(self, target: str) -> None:
        # Delegate to the inner backend
        await self.inner.remove(target)

    async def trash(self, target: str) -> None:
        # Delegate to the inner backend
        await self.inner.trash(target)

    async def empty_trash(self, older_than: timedelta) -> int:
        # Delegate to the inner backend
        return await self.inner.empty_trash(older_than)

    async def exists(self, target: str) -> bool:
        # Delegate to the inner backend
        return await self.inner.exists(target)

    def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Delegate to the inner backend
        return self.inner.iter_files(prefix)

    def iter_stored_files(self, prefix: str) -> AsyncIterator[StoredFile]:
        # Delegate to the inner backend
        return self.inner.iter_stored_files(prefix)

    async def find_stored_files(self, keys: list[str]) -> dict[str, StoredFile]:
        # Delegate to the inner backend
        return await self.inner.find_stored_files(keys)

    def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Delegate to the inner backend
        return self.inner.read_range(target, start, end)

    def open_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Delegate to the inner backend
        return self.inner.open_local(target)

    def edit_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Delegate to the inner backend
        return self.inner.edit_local(target)

    async def stage(self, local: Path) -> str:
        # Check extension and size, then put under a new uuid7 key (consumes local)
        suffix = local.suffix.lower()
        if suffix not in self.extensions:
            raise InvalidInputError(f"extension not allowed: {suffix}")

        stat = await asyncio.to_thread(local.stat)
        if stat.st_size > self.max_size:
            raise InvalidInputError(f"file too big: {stat.st_size} > {self.max_size}")

        key = f"{uuid.uuid7()}{suffix}"
        await self.inner.put(local, key)
        return f"{self.name}://{key}"

    async def cleanup(self, older_than: timedelta, keep: set[str], now: datetime | None = None) -> int:
        # Remove uuid7 files older than the limit, anything else is left alone; the refs in keep ("temp://<key>") are never removed
        if now is None:
            now = datetime.now(UTC)
        limit = now - older_than

        # Keys to remove, collected before removing
        expired: list[str] = []
        async for key in self.inner.iter_files(""):
            try:
                stem_id = uuid.UUID(PurePosixPath(key).stem)
            except ValueError:
                continue
            if stem_id.version != 7:
                continue
            if f"{self.name}://{key}" in keep:
                continue

            # Creation time is the 48-bit millisecond prefix
            created = datetime.fromtimestamp((stem_id.int >> 80) / 1000, UTC)
            if created < limit:
                expired.append(key)

        for key in expired:
            await self.inner.remove(key)

        return len(expired)
