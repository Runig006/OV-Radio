import asyncio
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

from ov_radio.modules.module_log import LogSeverity, log

from .url_fetcher import UrlFetcher


class ManagedArchive:
    # A folder of a tar or zip archive the module unpacks into its bin/ the first time it is needed. The member is a folder
    # under the top folder of the archive (name-version/server); it is unpacked aside and moved into place

    def __init__(self, fetcher: UrlFetcher, path: Path, url: str, member: str) -> None:
        self.fetcher = fetcher
        self.path = path
        self.url = url
        self.member = member
        self.lock = asyncio.Lock()

    async def ensure(self) -> Path:
        async with self.lock:
            if not self.path.is_dir():
                await self.download()
        return self.path

    async def download(self) -> None:
        log(LogSeverity.INFO, f"Downloading {self.url}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        archive_path = self.path.with_name(self.path.name + ".download")
        await self.fetcher.fetch(self.url, archive_path)
        await asyncio.to_thread(self.unpack, archive_path)
        log(LogSeverity.INFO, f"Unpacked {self.path.name}")

    def unpack(self, archive_path: Path) -> None:
        unpack_dir = self.path.with_name(self.path.name + ".unpack")
        shutil.rmtree(unpack_dir, ignore_errors=True)
        if zipfile.is_zipfile(archive_path):
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(unpack_dir)
        else:
            with tarfile.open(archive_path) as archive:
                archive.extractall(unpack_dir, filter="data")
        top_folder = next(unpack_dir.iterdir())
        os.replace(top_folder / self.member, self.path)
        shutil.rmtree(unpack_dir)
        archive_path.unlink()
