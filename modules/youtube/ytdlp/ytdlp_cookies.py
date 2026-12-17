import asyncio
import hashlib
import os
from pathlib import Path

from ov_radio.modules.module_log import LogSeverity, log

COOKIES_FILE = "cookies.txt"
HASH_FILE = "cookies.txt.sha256"


class YtdlpCookies:
    # The cookies setting is the content of a Netscape cookies.txt; yt-dlp needs a file, so it is written to the work
    # folder of the module only when the setting changed (the sha256 of what was written is kept next to it). An empty
    # setting means no cookies and the file goes away. The content is never logged

    def __init__(self, directory: Path) -> None:
        self.path = directory / COOKIES_FILE
        self.hash_path = directory / HASH_FILE
        self.lock = asyncio.Lock()

    async def prepare(self, cookies: str | None) -> Path | None:
        # The file to give yt-dlp, None without cookies; two calls never write at once
        async with self.lock:
            return await asyncio.to_thread(self.sync_files, cookies)

    def sync_files(self, cookies: str | None) -> Path | None:
        if cookies is None or not cookies.strip():
            if self.path.exists():
                self.path.unlink()
                self.hash_path.unlink(missing_ok=True)
                log(LogSeverity.INFO, "Cookies removed")
            return None

        # Unchanged: the file is already there
        digest = hashlib.sha256(cookies.encode("utf-8")).hexdigest()
        if self.path.is_file() and self.hash_path.is_file() and self.hash_path.read_text(encoding="utf-8") == digest:
            return self.path

        # Written beside the final name and moved, so yt-dlp never reads half a file; private to the user outside Windows
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_name(COOKIES_FILE + ".tmp")
        text = cookies.replace("\r\n", "\n")
        if not text.endswith("\n"):
            text = text + "\n"
        temporary_path.write_text(text, encoding="utf-8", newline="\n")
        if os.name != "nt":
            temporary_path.chmod(0o600)
        os.replace(temporary_path, self.path)
        self.hash_path.write_text(digest, encoding="utf-8")
        log(LogSeverity.INFO, "Cookies written")
        return self.path
