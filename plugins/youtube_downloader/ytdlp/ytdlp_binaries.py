import asyncio
import time
from pathlib import Path
from typing import Any

from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.managed_archive import ManagedArchive
from ov_radio.modules.base.managed_binary import ManagedBinary
from ov_radio.modules.base.module_error import ModuleError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.services.files.binaries.asset import ANY_PLATFORM, Asset

# The official builds of yt-dlp, by platform tag; every darwin machine takes the macOS one
YTDLP_RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
YTDLP_ASSETS = {
    "win32_amd64": Asset(url=f"{YTDLP_RELEASE_URL}yt-dlp.exe"),
    "linux_x86_64": Asset(url=f"{YTDLP_RELEASE_URL}yt-dlp_linux"),
    "linux_aarch64": Asset(url=f"{YTDLP_RELEASE_URL}yt-dlp_linux_aarch64"),
    "darwin_arm64": Asset(url=f"{YTDLP_RELEASE_URL}yt-dlp_macos"),
    "darwin_x86_64": Asset(url=f"{YTDLP_RELEASE_URL}yt-dlp_macos"),
}

# The official zips of deno, the JavaScript runtime yt-dlp recommends for YouTube
DENO_RELEASE_URL = "https://github.com/denoland/deno/releases/latest/download/"
DENO_ASSETS = {
    "win32_amd64": Asset(url=f"{DENO_RELEASE_URL}deno-x86_64-pc-windows-msvc.zip", kind="zip", member="deno.exe"),
    "linux_x86_64": Asset(url=f"{DENO_RELEASE_URL}deno-x86_64-unknown-linux-gnu.zip", kind="zip", member="deno"),
    "linux_aarch64": Asset(url=f"{DENO_RELEASE_URL}deno-aarch64-unknown-linux-gnu.zip", kind="zip", member="deno"),
    "darwin_arm64": Asset(url=f"{DENO_RELEASE_URL}deno-aarch64-apple-darwin.zip", kind="zip", member="deno"),
    "darwin_x86_64": Asset(url=f"{DENO_RELEASE_URL}deno-x86_64-apple-darwin.zip", kind="zip", member="deno"),
}

# The bgutil plugin of yt-dlp: a zip that yt-dlp reads as it is from a plugin folder, the same on every platform
POT_PLUGIN_FILE = "bgutil-ytdlp-pot-provider.zip"
POT_PLUGIN_ASSETS = {
    ANY_PLATFORM: Asset(url=f"https://github.com/Brainicism/bgutil-ytdlp-pot-provider/releases/latest/download/{POT_PLUGIN_FILE}"),
}
POT_PLUGIN_DIRECTORY = "yt-dlp-plugins"

# The PO token server of the same project: the server/ folder of its source release (the version the server was checked with),
# unpacked into bin/. The packages it needs are installed by the module the first time it runs.
POT_SERVER_VERSION = "2.0.2"
POT_SERVER_ASSET = Asset(
    url=f"https://github.com/Brainicism/bgutil-ytdlp-pot-provider/archive/refs/tags/{POT_SERVER_VERSION}.tar.gz",
    kind="tar.gz",
    member="server",
)

# The file with the time of the last update check, next to the binary
LAST_UPDATE_FILE = ".last_update"

HEALTH_TIMEOUT_SECONDS = 30.0
UPDATE_TIMEOUT_SECONDS = 120.0
SECONDS_PER_HOUR = 3600
STDERR_TAIL_CHARS = 500


class YtdlpBinaries:
    # The files the module downloads and keeps itself in its bin/: yt-dlp (kept up to date), deno, the bgutil plugin and the bgutil server

    def __init__(self, context: ModuleContext) -> None:
        self.context = context
        self.ytdlp = ManagedBinary(context, "yt-dlp", YTDLP_ASSETS)
        self.deno = ManagedBinary(context, "deno", DENO_ASSETS)
        self.pot_plugin = ManagedBinary(
            context,
            "bgutil_ytdlp_pot_provider",
            POT_PLUGIN_ASSETS,
            directory=context.directory / "bin" / POT_PLUGIN_DIRECTORY,
            file_name=POT_PLUGIN_FILE,
            executable=False,
        )
        self.pot_server = ManagedArchive(context, "bgutil_pot_server", POT_SERVER_ASSET)
        self.binary_dir = self.ytdlp.directory
        self.update_lock = asyncio.Lock()

    def write_last_update(self) -> None:
        try:
            (self.binary_dir / LAST_UPDATE_FILE).write_text(str(time.time()), encoding="utf-8")
        except OSError as error:
            self.context.logger.warning("Could not write %s: %s", LAST_UPDATE_FILE, error)

    def is_update_due(self, interval_hours: int) -> bool:
        # No file, or one nobody can read, means the check was never done
        try:
            last_update = float((self.binary_dir / LAST_UPDATE_FILE).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return True
        return time.time() - last_update >= interval_hours * SECONDS_PER_HOUR

    async def update_if_due(self, binary: Path, settings: dict[str, Any]) -> None:
        interval_hours = settings["update_interval_hours"]
        if not self.is_update_due(interval_hours):
            return

        # One update at a time; whoever waited finds the check already done
        async with self.update_lock:
            if not self.is_update_due(interval_hours):
                return

            # A failed update is logged and never stops the call; the check counts as done so a broken network is not retried at every call
            try:
                result = await self.context.run_binary(binary, ["-U"], UPDATE_TIMEOUT_SECONDS)
                if result.returncode != 0:
                    self.context.logger.warning("yt-dlp -U exited with %s: %s", result.returncode, result.stderr.strip()[-STDERR_TAIL_CHARS:])
                else:
                    self.context.logger.info("yt-dlp -U: %s", result.stdout.strip()[-STDERR_TAIL_CHARS:])
            except (ModuleError, OSError) as error:
                self.context.logger.warning("yt-dlp -U failed: %s", error)
            self.write_last_update()

    async def ensure_binary(self) -> Path:
        # A binary that was just downloaded is up to date
        existed = self.ytdlp.find() is not None
        binary = await self.ytdlp.ensure()
        if not existed:
            self.write_last_update()
        return binary

    async def prepare_binary(self, settings: dict[str, Any]) -> Path:
        # Before every call that runs yt-dlp: it exists and it is not older than the setting allows
        binary = await self.ensure_binary()
        await self.update_if_due(binary, settings)
        return binary

    async def read_version(self, path: Path) -> str:
        # The first line of what the binary prints for --version, e.g. 2026.12.12 or "deno 2.1.4 (stable...)"
        result = await self.context.run_binary(path, ["--version"], HEALTH_TIMEOUT_SECONDS)
        if result.returncode != 0:
            raise PermanentError(result.stderr.strip()[-STDERR_TAIL_CHARS:] or f"{path.name} exited with {result.returncode}")
        lines = result.stdout.strip().splitlines()
        if not lines:
            raise PermanentError(f"{path.name} printed no version")
        return lines[0].strip()
