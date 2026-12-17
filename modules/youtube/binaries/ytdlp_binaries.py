import asyncio
import platform
import sys
import time
from pathlib import Path

from ov_radio.modules.module_log import LogSeverity, log

from .binary_runner import BinaryRunner
from .managed_archive import ManagedArchive
from .managed_binary import ManagedBinary
from .url_fetcher import UrlFetcher

# The official builds of yt-dlp by platform; every mac takes the same one
YTDLP_RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
YTDLP_ASSETS = {
    "win32_amd64": YTDLP_RELEASE_URL + "yt-dlp.exe",
    "linux_x86_64": YTDLP_RELEASE_URL + "yt-dlp_linux",
    "linux_aarch64": YTDLP_RELEASE_URL + "yt-dlp_linux_aarch64",
    "darwin_arm64": YTDLP_RELEASE_URL + "yt-dlp_macos",
    "darwin_x86_64": YTDLP_RELEASE_URL + "yt-dlp_macos",
}

# The official zips of deno, the JavaScript runtime yt-dlp needs for the challenges of YouTube
DENO_RELEASE_URL = "https://github.com/denoland/deno/releases/latest/download/"
DENO_ASSETS = {
    "win32_amd64": DENO_RELEASE_URL + "deno-x86_64-pc-windows-msvc.zip",
    "linux_x86_64": DENO_RELEASE_URL + "deno-x86_64-unknown-linux-gnu.zip",
    "linux_aarch64": DENO_RELEASE_URL + "deno-aarch64-unknown-linux-gnu.zip",
    "darwin_arm64": DENO_RELEASE_URL + "deno-aarch64-apple-darwin.zip",
    "darwin_x86_64": DENO_RELEASE_URL + "deno-x86_64-apple-darwin.zip",
}

# The bgutil plugin of yt-dlp, a zip yt-dlp reads as it is from a plugin folder, and the PO token server of the same
# project: the server/ folder of the release it was checked with
POT_PLUGIN_FILE = "bgutil-ytdlp-pot-provider.zip"
POT_PLUGIN_URL = "https://github.com/Brainicism/bgutil-ytdlp-pot-provider/releases/latest/download/" + POT_PLUGIN_FILE
POT_PLUGIN_FOLDER = "yt-dlp-plugins"
POT_SERVER_VERSION = "2.0.2"
POT_SERVER_URL = f"https://github.com/Brainicism/bgutil-ytdlp-pot-provider/archive/refs/tags/{POT_SERVER_VERSION}.tar.gz"
POT_SERVER_FOLDER = "bgutil_pot_server"

# The time of the last update check, next to yt-dlp
LAST_UPDATE_FILE = ".last_update"
UPDATE_TIMEOUT_SECONDS = 120.0
SECONDS_PER_HOUR = 3600
STDERR_TAIL_CHARS = 500


class YtdlpBinaries:
    # What the module keeps in its bin/: yt-dlp, which asks for a newer version every update_interval_hours, deno, and
    # the bgutil plugin and server for the PO tokens

    def __init__(self, bin_dir: Path, runner: BinaryRunner) -> None:
        self.bin_dir = bin_dir
        self.runner = runner
        self.update_lock = asyncio.Lock()

        # A platform without builds fails the module when it loads
        platform_tag = f"{sys.platform}_{platform.machine().lower()}"
        if platform_tag not in YTDLP_ASSETS:
            raise ValueError(f"yt-dlp and deno have no build for {platform_tag}")
        executable_suffix = ""
        if sys.platform == "win32":
            executable_suffix = ".exe"

        fetcher = UrlFetcher()
        self.ytdlp = ManagedBinary(fetcher, bin_dir / ("yt-dlp" + executable_suffix), YTDLP_ASSETS[platform_tag], None,
                                   True)
        self.deno = ManagedBinary(fetcher, bin_dir / ("deno" + executable_suffix), DENO_ASSETS[platform_tag],
                                  "deno" + executable_suffix, True)
        self.pot_plugin = ManagedBinary(fetcher, bin_dir / POT_PLUGIN_FOLDER / POT_PLUGIN_FILE, POT_PLUGIN_URL, None, False)
        self.pot_server = ManagedArchive(fetcher, bin_dir / POT_SERVER_FOLDER, POT_SERVER_URL, "server")

    async def prepare_ytdlp(self, update_interval_hours: int) -> Path:
        # Before every call: yt-dlp exists, and one that was just downloaded is up to date
        is_missing = not self.ytdlp.path.is_file()
        ytdlp = await self.ytdlp.ensure()
        if is_missing:
            self.write_last_update()
        await self.update_if_due(ytdlp, update_interval_hours)
        return ytdlp

    async def update_if_due(self, ytdlp: Path, update_interval_hours: int) -> None:
        if not self.is_update_due(update_interval_hours):
            return

        # One update at a time; whoever waited finds the check done
        async with self.update_lock:
            if not self.is_update_due(update_interval_hours):
                return

            # A failed update is logged and never stops the call; it counts as done, so a broken network is not retried
            # at every call
            try:
                result = await self.runner.run(ytdlp, ["-U"], UPDATE_TIMEOUT_SECONDS, None)
                if result.returncode == 0:
                    log(LogSeverity.INFO, f"yt-dlp -U: {result.stdout.strip()[-STDERR_TAIL_CHARS:]}")
                else:
                    log(LogSeverity.WARNING, f"yt-dlp -U exited with {result.returncode}: {result.stderr.strip()[-STDERR_TAIL_CHARS:]}")
            except (OSError, TimeoutError) as error:
                log(LogSeverity.WARNING, f"yt-dlp -U failed: {error}")
            self.write_last_update()

    def is_update_due(self, update_interval_hours: int) -> bool:
        last_update_path = self.bin_dir / LAST_UPDATE_FILE
        if not last_update_path.is_file():
            return True
        last_update = float(last_update_path.read_text(encoding="utf-8"))
        return time.time() - last_update >= update_interval_hours * SECONDS_PER_HOUR

    def write_last_update(self) -> None:
        (self.bin_dir / LAST_UPDATE_FILE).write_text(str(time.time()), encoding="utf-8")
