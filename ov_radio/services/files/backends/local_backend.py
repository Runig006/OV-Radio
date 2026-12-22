import asyncio
import itertools
import os
import shutil
import stat
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import AsyncIterator

from ov_radio.services.files.backends.stored_file import StoredFile

# Folder of the trashed files, under the root
TRASH_FOLDER = ".trash"

# Files a walk hands over at a time
WALK_BATCH_SIZE = 1000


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
        trash_path = self.root / TRASH_FOLDER / target

        if not await asyncio.to_thread(source_path.exists):
            return

        # A move keeps the time of the file, so it gets the one it went to the trash, the one empty_trash counts from
        await asyncio.to_thread(trash_path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.replace, source_path, trash_path)
        await asyncio.to_thread(os.utime, trash_path)

    async def empty_trash(self, older_than: timedelta) -> int:
        # The trashed files older than the limit go for good, and the folders they leave empty
        limit = datetime.now(UTC) - older_than
        return await asyncio.to_thread(self.remove_trashed_files, limit.timestamp())

    def remove_trashed_files(self, limit: float) -> int:
        trash_path = self.root / TRASH_FOLDER
        removed = 0
        if not trash_path.exists():
            return removed
        for root_dir, dirs, filenames in os.walk(trash_path, topdown=False):
            for filename in filenames:
                file_path = Path(root_dir) / filename
                if file_path.stat().st_mtime < limit:
                    file_path.unlink()
                    removed = removed + 1
            folder_path = Path(root_dir)
            if folder_path != trash_path and not any(folder_path.iterdir()):
                folder_path.rmdir()
        return removed

    async def exists(self, target: str) -> bool:
        # Check if target exists
        return await asyncio.to_thread((self.root / target).exists)

    async def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Keys under prefix, skipping .trash and .tmp
        async for stored_file in self.iter_stored_files(prefix):
            yield stored_file.key

    async def iter_stored_files(self, prefix: str) -> AsyncIterator[StoredFile]:
        # Files under prefix with their size and time, skipping .trash and .tmp; a local file has no md5 to give. The
        # walk goes on in a thread a batch at a time, so it never sits whole in memory
        walker = self.walk_stored_files(self.root / prefix)
        while True:
            stored_files = await asyncio.to_thread(self.take_stored_files, walker)
            if not stored_files:
                return
            for stored_file in stored_files:
                yield stored_file

    def take_stored_files(self, walker: Iterator[StoredFile]) -> list[StoredFile]:
        return list(itertools.islice(walker, WALK_BATCH_SIZE))

    def walk_stored_files(self, prefix_path: Path) -> Iterator[StoredFile]:
        if not prefix_path.exists():
            return
        for root_dir, dirs, filenames in os.walk(prefix_path):
            for filename in filenames:
                file_path = Path(root_dir) / filename
                key = file_path.relative_to(self.root).as_posix()
                parts = key.split("/")
                if TRASH_FOLDER in parts or ".tmp" in parts:
                    continue
                stored_file = self.stat_stored_file(key)
                if stored_file is not None:
                    yield stored_file

    async def find_stored_files(self, keys: list[str]) -> dict[str, StoredFile]:
        # The ones of a batch of keys that are there, all looked at in a single trip to a thread
        return await asyncio.to_thread(self.stat_stored_files, keys)

    def stat_stored_files(self, keys: list[str]) -> dict[str, StoredFile]:
        files_by_key: dict[str, StoredFile] = {}
        for key in keys:
            stored_file = self.stat_stored_file(key)
            if stored_file is not None:
                files_by_key[key] = stored_file
        return files_by_key

    def stat_stored_file(self, key: str) -> StoredFile | None:
        # None when there is no file at key: never was, or moved away since it was listed
        try:
            file_stat = (self.root / key).stat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(file_stat.st_mode):
            return None
        return StoredFile(
            key=key,
            size=file_stat.st_size,
            modified_at=datetime.fromtimestamp(file_stat.st_mtime, UTC),
            md5=None,
        )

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

    @asynccontextmanager
    async def open_local(self, target: str) -> AsyncIterator[Path]:
        # Read-only: the real path
        yield self.root / target

    @asynccontextmanager
    async def edit_local(self, target: str) -> AsyncIterator[Path]:
        # Editable: the real path
        yield self.root / target
