import asyncio
import os
import sys
import zipfile
from pathlib import Path

from ov_radio.modules.module_log import LogSeverity, log

from .url_fetcher import UrlFetcher


class ManagedBinary:
    # A file the module downloads into its bin/ the first time it is needed: the file as it is, or one member of a zip.
    # It is written beside its final name and moved, so nobody runs half a file

    def __init__(self, fetcher: UrlFetcher, path: Path, url: str, zip_member: str | None, executable: bool) -> None:
        self.fetcher = fetcher
        self.path = path
        self.url = url
        self.zip_member = zip_member
        self.executable = executable
        self.lock = asyncio.Lock()

    async def ensure(self) -> Path:
        async with self.lock:
            if not self.path.is_file():
                await self.download()
        return self.path

    async def download(self) -> None:
        log(LogSeverity.INFO, f"Downloading {self.url}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        download_path = self.path.with_name(self.path.name + ".download")
        await self.fetcher.fetch(self.url, download_path)
        await asyncio.to_thread(self.install, download_path)
        log(LogSeverity.INFO, f"Downloaded {self.path.name}")

    def install(self, download_path: Path) -> None:
        if self.zip_member is None:
            os.replace(download_path, self.path)
        else:
            self.extract_member(download_path)
        if self.executable and sys.platform != "win32":
            self.path.chmod(0o755)

    def extract_member(self, zip_path: Path) -> None:
        member_path = self.path.with_name(self.path.name + ".member")
        with zipfile.ZipFile(zip_path) as archive:
            with archive.open(self.zip_member) as member:
                member_path.write_bytes(member.read())
        os.replace(member_path, self.path)
        zip_path.unlink()
