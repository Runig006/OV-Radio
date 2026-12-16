from typing import Any

from .ytdlp_binaries import YtdlpBinaries
from .ytdlp_cookies import YtdlpCookies
from .ytdlp_pot_server import YtdlpPotServer


class YtdlpAccess:
    # What yt-dlp needs to get past YouTube, from the settings: cookies, a JavaScript runtime and a PO token provider

    def __init__(self, binaries: YtdlpBinaries, cookies: YtdlpCookies, pot_server: YtdlpPotServer) -> None:
        self.binaries = binaries
        self.cookies = cookies
        self.pot_server = pot_server

    async def find_pot_base_url(self, settings: dict[str, Any]) -> str | None:
        # The server the bgutil plugin asks: the one of the setting, or the local one, which starts here if it is not running
        provider = settings["pot_provider"]
        if provider == "external":
            if not settings["pot_provider_url"]:
                self.binaries.context.logger.warning("pot_provider is external but pot_provider_url is empty: no PO token provider is used")
                return None
            return settings["pot_provider_url"]
        if provider == "local":
            return await self.pot_server.ensure_running(settings["pot_local_port"])
        return None

    async def build_args(self, settings: dict[str, Any]) -> list[str]:
        # On any call and not only on downloads
        args: list[str] = []

        # Cookies, a file the module writes from the setting
        cookies_path = await self.cookies.prepare(settings["cookies"])
        if cookies_path is not None:
            args += ["--cookies", str(cookies_path)]

        # JavaScript runtime, the deno of the module's own bin/
        if settings["js_runtime_enabled"]:
            deno = await self.binaries.deno.ensure()
            args += ["--js-runtimes", f"deno:{deno}"]

        # PO token provider: the bgutil plugin of yt-dlp and the server it asks
        base_url = await self.find_pot_base_url(settings)
        if base_url is not None:
            plugin = await self.binaries.pot_plugin.ensure()
            args += ["--plugin-dirs", str(plugin.parent)]
            args += ["--extractor-args", f"youtubepot-bgutilhttp:base_url={base_url}"]
        return args

    def describe(self, settings: dict[str, Any]) -> str:
        # Which of the ways to get past YouTube are set up, never their values
        parts: list[str] = []
        parts.append(f"cookies: {'yes' if settings['cookies'] else 'no'}")
        provider = settings["pot_provider"]
        if provider == "local":
            if self.pot_server.is_running():
                provider = "local (running)"
            else:
                provider = "local (stopped)"
        parts.append(f"pot_provider: {provider}")
        return ", ".join(parts)
