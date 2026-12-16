import asyncio
import hashlib
import os
from pathlib import Path

from ov_radio.modules.base.context import ModuleContext

COOKIES_FILE = "cookies.txt"
HASH_FILE = "cookies.txt.sha256"


class YtdlpCookies:
    # The cookies setting is the content of a Netscape cookies.txt; yt-dlp needs a file, so it is written to the work
    # folder of the module, and only when the setting changed (the sha256 of what was written is kept next to it).
    # An empty setting means no cookies: the file goes away. The content is never logged.

    def __init__(self, context: ModuleContext, directory: Path) -> None:
        self.context = context
        self.path = directory / COOKIES_FILE
        self.hash_path = directory / HASH_FILE
        self.lock = asyncio.Lock()

    async def prepare(self, cookies: str | None) -> Path | None:
        # The path to give yt-dlp, None when there are no cookies; calls in turn, so two never write at once
        async with self.lock:
            return await asyncio.to_thread(self.sync_files, cookies)

    def read_stored_hash(self) -> str | None:
        try:
            return self.hash_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None

    def sync_files(self, cookies: str | None) -> Path | None:
        if cookies is None or not cookies.strip():
            if self.path.exists() or self.hash_path.exists():
                self.path.unlink(missing_ok=True)
                self.hash_path.unlink(missing_ok=True)
                self.context.logger.info("Cookies removed")
            return None

        # Unchanged: the file is already there
        digest = hashlib.sha256(cookies.encode("utf-8")).hexdigest()
        if self.read_stored_hash() == digest and self.path.is_file():
            return self.path

        # Written beside the final name and moved, so yt-dlp never reads half a file; the file is private to the user on POSIX
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(COOKIES_FILE + ".tmp")
        text = cookies.replace("\r\n", "\n")
        if not text.endswith("\n"):
            text += "\n"
        temporary.write_text(text, encoding="utf-8", newline="\n")
        if os.name != "nt":
            temporary.chmod(0o600)
        os.replace(temporary, self.path)
        self.hash_path.write_text(digest, encoding="utf-8")
        self.context.logger.info("Cookies written")
        return self.path
