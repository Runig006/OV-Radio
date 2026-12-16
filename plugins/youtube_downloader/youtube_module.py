from pathlib import Path
from typing import TYPE_CHECKING, Any

from ov_radio.config import get_settings
from ov_radio.database import worker_session_factory
from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.module import Module
from ov_radio.modules.base.module_error import ModuleError
from ov_radio.modules.base.module_health import ModuleHealth

from .downloader.youtube_downloader import YouTubeDownloader
from .downloader.youtube_tracks import YoutubeTracks
from .ytdlp.ytdlp_access import YtdlpAccess
from .ytdlp.ytdlp_binaries import YtdlpBinaries
from .ytdlp.ytdlp_cookies import YtdlpCookies
from .ytdlp.ytdlp_pot_server import YtdlpPotServer

if TYPE_CHECKING:
    from ov_radio.modules.base.registry import ModuleRegistry


class YouTubeModule(Module):
    # Brings songs from YouTube and YouTube Music with yt-dlp; the module only builds and registers its parts

    def __init__(self, context: ModuleContext) -> None:
        super().__init__(context)
        work_dir = Path(get_settings().work_dir) / "youtube"
        self.binaries = YtdlpBinaries(context)
        self.cookies = YtdlpCookies(context, work_dir)
        self.pot_server = YtdlpPotServer(context, self.binaries)
        self.access = YtdlpAccess(self.binaries, self.cookies, self.pot_server)
        self.downloader = YouTubeDownloader(
            context,
            self.binaries,
            self.access,
            YoutubeTracks(context, self.binaries, self.access),
            worker_session_factory,
            work_dir,
        )

    def register(self, registry: "ModuleRegistry") -> None:
        registry.add_downloader(self, self.downloader)

    async def stop(self) -> None:
        # The local PO token server is the only thing the module leaves running
        await self.pot_server.stop()

    async def health(self, settings: dict[str, Any]) -> ModuleHealth:
        # A binary that cannot be downloaded or does not answer is a health result, not an error
        try:
            ytdlp_path = await self.binaries.ensure_binary()
            ytdlp_version = await self.binaries.read_version(ytdlp_path)
        except (ModuleError, OSError) as error:
            return ModuleHealth(ok=False, message=str(error), version=None)

        # deno only matters when the JavaScript runtime is enabled; deno prints "deno 2.1.4 (...)" and then more lines
        if settings["js_runtime_enabled"]:
            try:
                deno_path = await self.binaries.deno.ensure()
                deno_line = await self.binaries.read_version(deno_path)
            except (ModuleError, OSError) as error:
                return ModuleHealth(ok=False, message=f"deno: {error}", version=ytdlp_version)
            deno_version = deno_line.removeprefix("deno ").split(" ")[0]
        else:
            deno_version = "disabled"

        message = f"yt-dlp {ytdlp_version}; deno {deno_version}; {self.access.describe(settings)}"
        return ModuleHealth(ok=True, message=message, version=ytdlp_version)
