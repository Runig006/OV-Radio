from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.services.crud.setting_service import SettingService

from .binaries.binary_runner import BinaryRunner
from .binaries.ytdlp_binaries import YtdlpBinaries
from .songs.youtube_reference import YoutubeReference
from .songs.youtube_songs import YoutubeSongs
from .ytdlp.ytdlp_access import YtdlpAccess
from .ytdlp.ytdlp_client import YtdlpClient
from .ytdlp.ytdlp_cookies import YtdlpCookies
from .ytdlp.ytdlp_pot_server import YtdlpPotServer


class YoutubeModule(Module):
    # YouTube and YouTube Music through yt-dlp, which the module downloads into its bin/ and keeps up to date. An unsure
    # downloader: the song takes the title of the video and the rest goes to info_hint
    SOURCE_TYPES = ("youtube.com",)

    def __init__(self) -> None:
        # Cookies go to the work folder, the binaries next to the module
        self.runner = BinaryRunner()
        self.binaries = YtdlpBinaries(Path(__file__).parent / "bin", self.runner)
        self.pot_server = YtdlpPotServer(self.binaries, self.runner)
        cookies = YtdlpCookies(Path(get_settings().work_dir) / "youtube")
        self.access = YtdlpAccess(self.binaries, cookies, self.pot_server)
        self.client = YtdlpClient(self.binaries, self.access, self.runner)
        self.reference = YoutubeReference()

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".timeout_seconds", "int", 900, {"min": 30})
        await setting_service.register(self.name + ".cookies", "secret", None, {"multiline": True})
        await setting_service.register(self.name + ".update_interval_hours", "int", 24, {"min": 1})
        await setting_service.register(self.name + ".js_runtime_enabled", "bool", True, {})
        await setting_service.register(self.name + ".pot_provider", "select", "none",
                                       {"choices": ["none", "local", "external"]})
        await setting_service.register(self.name + ".pot_provider_url", "string", None, {})
        await setting_service.register(self.name + ".pot_local_port", "int", 4416, {"min": 1024, "max": 65535})

    def list_ref_fields(self, source_type: str) -> list[dict[str, Any]]:
        url_field = {
            "key": "url",
            "type": "string",
            "default": None,
            "required": True,
        }
        return [url_field]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        self.reference.build_url(ref)

    async def stop_module(self) -> None:
        # The local PO token server is the only thing the module leaves running
        await self.pot_server.stop()

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        url = self.reference.build_url(source["ref"])
        songs = YoutubeSongs(self.client, session, cache_dir, settings, self.name)
        return songs.iterate_songs(url, origin)
