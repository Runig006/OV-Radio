from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import AsyncIterator, Protocol


class CatalogBackend(Protocol):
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
        # Move target to .trash/<target>, overwriting an older trashed copy
        ...

    async def exists(self, target: str) -> bool:
        # Check if target exists
        ...

    def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Async generator of keys under prefix, skipping .trash/ and .tmp/
        ...

    def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Read range from target, yielding 64 KiB chunks
        # end is inclusive, None = to the end
        ...

    async def download_url(self, target: str) -> str | None:
        # Return download URL: None for local, S3 presigned GET for S3
        ...

    def open_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Context manager for read-only local path
        ...

    def edit_local(self, target: str) -> AbstractAsyncContextManager[Path]:
        # Context manager for local path; changes kept on normal exit
        ...
