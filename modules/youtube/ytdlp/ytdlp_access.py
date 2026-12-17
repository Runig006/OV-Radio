from typing import Any

from ov_radio.modules.module_log import LogSeverity, log

from ..binaries.ytdlp_binaries import YtdlpBinaries
from .ytdlp_cookies import YtdlpCookies
from .ytdlp_pot_server import YtdlpPotServer


class YtdlpAccess:
    # What yt-dlp needs to get past YouTube, from the settings: cookies, a JavaScript runtime and a PO token provider

    def __init__(self, binaries: YtdlpBinaries, cookies: YtdlpCookies, pot_server: YtdlpPotServer) -> None:
        self.binaries = binaries
        self.cookies = cookies
        self.pot_server = pot_server

    async def build_args(self, settings: dict[str, Any]) -> list[str]:
        # On every call, not only on downloads
        args = []

        # Cookies, a file the module writes from the setting
        cookies_path = await self.cookies.prepare(settings["cookies"])
        if cookies_path is not None:
            args.extend(["--cookies", str(cookies_path)])

        # JavaScript runtime, the deno of the module's own bin/
        if settings["js_runtime_enabled"]:
            deno = await self.binaries.deno.ensure()
            args.extend(["--js-runtimes", f"deno:{deno}"])

        # PO token provider: the bgutil plugin of yt-dlp and the server it asks
        base_url = await self.find_pot_base_url(settings)
        if base_url is not None:
            plugin = await self.binaries.pot_plugin.ensure()
            args.extend(["--plugin-dirs", str(plugin.parent)])
            args.extend(["--extractor-args", f"youtubepot-bgutilhttp:base_url={base_url}"])
        return args

    async def find_pot_base_url(self, settings: dict[str, Any]) -> str | None:
        # The server of the setting, or the local one, which starts here when it is not running
        if settings["pot_provider"] == "external":
            if not settings["pot_provider_url"]:
                log(LogSeverity.WARNING, "pot_provider is external but pot_provider_url is empty: no PO token provider is used")
                return None
            return settings["pot_provider_url"]
        if settings["pot_provider"] == "local":
            return await self.pot_server.ensure_running(settings["pot_local_port"])
        return None
