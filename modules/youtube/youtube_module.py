from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

from ytmusicapi import YTMusic

from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.setting_service import SettingService

from .accounts.youtube_account import YoutubeAccount
from .binaries.binary_runner import BinaryRunner
from .binaries.ytdlp_binaries import YtdlpBinaries
from .songs.youtube_finder import YoutubeFinder
from .songs.youtube_reference import YoutubeReference
from .songs.youtube_songs import YoutubeSongs
from .ytdlp.ytdlp_access import YtdlpAccess
from .ytdlp.ytdlp_client import YtdlpClient
from .ytdlp.ytdlp_pot_server import YtdlpPotServer

# The segments of SponsorBlock yt-dlp can cut out of a video
SPONSORBLOCK_CATEGORIES = ["sponsor", "intro", "outro", "selfpromo", "preview", "filler", "interaction", "music_offtopic"]


class YoutubeModule(Module):
    # YouTube and YouTube Music through yt-dlp, which the module keeps up to date in its bin/
    SOURCE_TYPES = ("youtube.com",)

    # The session of YouTube the downloads use: the one of the user of the work, or the one of the server
    ACCOUNTS = (YoutubeAccount,)
    DOWNLOAD_ACCOUNT = "youtube"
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
        await setting_service.register(self.name + ".wait_seconds", "int", 5, {"min": 0})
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
        self.access = YtdlpAccess(self.binaries, self.pot_server)
        self.client = YtdlpClient(self.binaries, self.access, self.runner, get_module_registry().blocks, self.name)
        # YouTube Music without an account, for the search of songs
        self.music = YTMusic()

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

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleCall,
                              cache_dir: Path) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        url = self.reference.build_url(source["ref"])
        songs = YoutubeSongs(self.client, call, cache_dir, self.name, self.module_comments)
        return songs.iterate_songs(url, origin)

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # The id is the plain video id
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    async def download_songs(self, song_ids: list[int], call: ModuleCall,
                             cache_dir: Path) -> bool | AsyncIterator[tuple[Song, bool]]:
        songs = YoutubeSongs(self.client, call, cache_dir, self.name, self.module_comments)
        song_by_video_id = await songs.find_video_songs(song_ids)
        if not song_by_video_id:
            return False
        return songs.iterate_song_ids(song_by_video_id)

    async def find_song(self, wanted: Song, expires_at: datetime | None, call: ModuleCall) -> Song | None:
        return await YoutubeFinder(self.music, call.session, self.name).find_song(wanted, expires_at)

    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        return await YoutubeFinder(self.music, call.session, self.name).list_found_songs(wanted)

    async def add_found_song(self, found: Song, call: ModuleCall) -> Song:
        return await YoutubeFinder(self.music, call.session, self.name).add_found_song(found)

    async def suggest_songs(self, seed: Song, limit: int, call: ModuleCall) -> list[Song]:
        # With the own account of the user in the call the radio is the one YouTube Music plays to that account
        account = call.accounts[YoutubeAccount.NAME]
        return await YoutubeFinder(self.music, call.session, self.name).suggest_songs(seed, limit, account)

    # endregion
