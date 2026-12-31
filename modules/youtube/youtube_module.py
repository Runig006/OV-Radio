from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from ytmusicapi import YTMusic

from ov_radio.models.song import Song
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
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
        port_limits = {
            "min": 1024,
            "max": 65535,
        }
        await setting_service.register(self.name + ".pot_local_port", "int", 4416, port_limits)
        await setting_service.register(self.name + ".cut_silence", "bool", False, {})
        await setting_service.register(self.name + ".sponsorblock_categories", "multiselect", [],
                                       {"choices": SPONSORBLOCK_CATEGORIES})

    async def start_module(self, context: ModuleContext) -> None:
        self.access = YtdlpAccess(self.binaries, self.pot_server)
        self.client = YtdlpClient(self.binaries, self.access, self.runner, get_module_registry().blocks, self.name)
        # YouTube Music without an account, for the search of songs
        self.music = YTMusic()

    async def stop_module(self) -> None:
        # The local PO token server is the only thing the module leaves running
        await self.pot_server.stop()

    def list_resources_forms(self) -> list[dict[str, Any]]:
        url_field = {
            "key": "url",
            "type": "string",
            "default": None,
            "required": True,
        }
        form = {
            "type": "youtube.com",
            "fields": [url_field],
        }
        return [form]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        self.reference.build_url(ref)

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        try:
            url = self.reference.build_url(source["ref"])
        except InvalidRefError:
            return False
        songs = YoutubeSongs(self.client, context, self.name, self.module_comments)
        return songs.iterate_songs(url, origin, hint)

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # The id is the plain video id
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    async def download_songs(self, song_ids: list[int], context: ModuleContext) -> AsyncIterator[tuple[Song, bool]]:
        songs = YoutubeSongs(self.client, context, self.name, self.module_comments)
        song_by_video_id = await songs.find_video_songs(song_ids)
        async for song, is_downloaded in songs.iterate_song_ids(song_by_video_id):
            yield song, is_downloaded

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        return await YoutubeFinder(self.music, context.session, self.name).find_song_sources(hints)

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        # With the own account of the user in the call the radio is the one YouTube Music plays to that account
        account = context.accounts[YoutubeAccount.NAME]
        return await YoutubeFinder(self.music, context.session, self.name).suggest_songs(seed_ids, limit, account)

    # endregion
