import asyncio
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator


class LocalBackend:
    # Local file system catalog backend

    def __init__(self, root: Path, work_dir: Path) -> None:
        self.root = root
        self.work_dir = work_dir

    async def put(self, local: Path, target: str) -> None:
        # Put local file to target, consuming local
        target_path = self.root / target

        # Target must not exist
        if await asyncio.to_thread(target_path.exists):
            raise FileExistsError(f"Target already exists: {target}")

        # Create parent directories and move the file
        await asyncio.to_thread(target_path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.move, local, target_path)

    async def move(self, source: str, target: str) -> None:
        # Move from source to target
        source_path = self.root / source
        target_path = self.root / target

        # Source must exist, target must not
        if not await asyncio.to_thread(source_path.exists):
            raise FileNotFoundError(f"Source not found: {source}")
        if await asyncio.to_thread(target_path.exists):
            raise FileExistsError(f"Target already exists: {target}")

        # Create parent directories and replace the file
        await asyncio.to_thread(target_path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.replace, source_path, target_path)

    async def remove(self, target: str) -> None:
        # Remove target, missing is fine
        target_path = self.root / target
        await asyncio.to_thread(target_path.unlink, missing_ok=True)

    async def trash(self, target: str) -> None:
        # Move to .trash/<target>, overwriting an older trashed copy
        source_path = self.root / target
        trash_path = self.root / ".trash" / target

        if not await asyncio.to_thread(source_path.exists):
            return

        await asyncio.to_thread(trash_path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.replace, source_path, trash_path)

    async def exists(self, target: str) -> bool:
        # Check if target exists
        return await asyncio.to_thread((self.root / target).exists)

    async def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Keys under prefix, skipping .trash and .tmp
        prefix_path = self.root / prefix

        def walk_files() -> list[str]:
            keys: list[str] = []
            if not prefix_path.exists():
                return keys
            for root_dir, dirs, filenames in os.walk(prefix_path):
                for filename in filenames:
                    file_path = Path(root_dir) / filename
                    key = file_path.relative_to(self.root).as_posix()
                    parts = key.split("/")
                    if ".trash" in parts or ".tmp" in parts:
                        continue
                    keys.append(key)
            return keys

        keys = await asyncio.to_thread(walk_files)
        for key in keys:
            yield key

    async def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Chunks of 64 KiB, end inclusive, None = to the end
        target_path = self.root / target
        file = await asyncio.to_thread(open, target_path, "rb")
        try:
            await asyncio.to_thread(file.seek, start)
            remaining = -1 if end is None else end - start + 1
            while remaining != 0:
                size = 65536 if remaining < 0 else min(65536, remaining)
                chunk = await asyncio.to_thread(file.read, size)
                if not chunk:
                    break
                if remaining > 0:
                    remaining -= len(chunk)
                yield chunk
        finally:
            await asyncio.to_thread(file.close)

    async def download_url(self, target: str) -> str | None:
        # Local backend has no URLs
        return None

    @asynccontextmanager
    async def open_local(self, target: str) -> AsyncIterator[Path]:
        # Read-only: the real path
        yield self.root / target

    @asynccontextmanager
    async def edit_local(self, target: str) -> AsyncIterator[Path]:
        # Editable: the real path
        yield self.root / target
