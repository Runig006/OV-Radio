from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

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

# The segments of SponsorBlock yt-dlp can cut out of a video
SPONSORBLOCK_CATEGORIES = ["sponsor", "intro", "outro", "selfpromo", "preview", "filler", "interaction", "music_offtopic"]


class YoutubeModule(Module):
    # YouTube and YouTube Music through yt-dlp, which the module keeps up to date in its bin/
    SOURCE_TYPES = ("youtube.com",)
    EXTERNAL_KEYS = {
        "youtube.com": {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://www.youtube.com/watch?v={id}",
                },
            },
            "icon": "fa-brands fa-youtube",
        },
    }

    def __init__(self) -> None:
        # The binaries next to the module
        self.runner = BinaryRunner()
        self.binaries = YtdlpBinaries(Path(__file__).parent / "bin", self.runner)
        self.pot_server = YtdlpPotServer(self.binaries, self.runner)
        self.reference = YoutubeReference()

    # region Module

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".timeout_seconds", "int", 900, {"min": 30})
        await setting_service.register(self.name + ".cookies", "secret", None, {"multiline": True})
        await setting_service.register(self.name + ".update_interval_hours", "int", 24, {"min": 1})
        await setting_service.register(self.name + ".js_runtime_enabled", "bool", True, {})
        await setting_service.register(self.name + ".pot_provider", "select", "none",
                                       {"choices": ["none", "local", "external"]})
        await setting_service.register(self.name + ".pot_provider_url", "string", None, {})
        await setting_service.register(self.name + ".pot_local_port", "int", 4416, {"min": 1024, "max": 65535})
        await setting_service.register(self.name + ".cut_silence", "bool", False, {})
        await setting_service.register(self.name + ".sponsorblock_categories", "multiselect", [],
                                       {"choices": SPONSORBLOCK_CATEGORIES})

    async def start_module(self) -> None:
        # The name is set by the registry after the constructor, so the cookies of the work folder are built here
        cookies = YtdlpCookies(self.get_work_dir())
        self.access = YtdlpAccess(self.binaries, cookies, self.pot_server)
        self.client = YtdlpClient(self.binaries, self.access, self.runner)

    async def stop_module(self) -> None:
        # The local PO token server is the only thing the module leaves running
        await self.pot_server.stop()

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

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        url = self.reference.build_url(source["ref"])
        songs = YoutubeSongs(self.client, session, cache_dir, settings, self.name, self.module_comments)
        return songs.iterate_songs(url, origin)

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # The id is the plain video id
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    def build_song_source(self, provider: str, key_type: str, external_id: str) -> dict[str, Any]:
        url = self.EXTERNAL_KEYS[provider]["key_types"][key_type]["url"].format(id=external_id)
        ref = {
            "url": url,
        }
        source = {
            "type": "youtube.com",
            "ref": ref,
            "options": {},
        }
        return source

    # endregion
