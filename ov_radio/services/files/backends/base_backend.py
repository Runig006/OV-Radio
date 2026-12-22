from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from pathlib import Path
from typing import AsyncIterator, Protocol

from ov_radio.services.files.backends.stored_file import StoredFile


class BaseBackend(Protocol):
    # Protocol for catalog storage backends
    # All targets are relative POSIX keys

    async def put(self, local: Path, target: str) -> None:
        # Put local file to target, consuming local (moved/uploaded, then gone)
        # Raises FileExistsError if target exists
        ...

    async def move(self, source: str, target: str) -> None:
        # Move one file from source to target
        # Raises FileExistsError if target exists
        # Raises FileNotFoundError if source missing
        ...

    async def remove(self, target: str) -> None:
        # Remove target, missing is fine
        ...

    async def trash(self, target: str) -> None:
        # Move target to .trash/<target>, overwriting an older trashed copy; its time is the one it went there
        ...

    async def empty_trash(self, older_than: timedelta) -> int:
        # Remove for good the trashed files that went there longer ago than older_than; answers how many
        ...

    async def exists(self, target: str) -> bool:
        # Check if target exists
        ...

    def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Async generator of keys under prefix, skipping .trash/ and .tmp/
        ...

    def iter_stored_files(self, prefix: str) -> AsyncIterator[StoredFile]:
        # Like iter_files, each file with its size, its time and the md5 when the storage knows it
        ...

    async def find_stored_files(self, keys: list[str]) -> dict[str, StoredFile]:
        # The ones of a batch of keys that are there, by key, like iter_stored_files gives them
        ...

    def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Read range from target, yielding 64 KiB chunks
        # end is inclusive, None = to the end
        ...

    def open_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Context manager for read-only local path
        ...

    def edit_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Context manager for local path; changes kept on normal exit
        ...
