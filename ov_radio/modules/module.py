from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.song import Song
from ov_radio.modules.module_comment_access import ModuleCommentAccess
from ov_radio.modules.module_key_access import ModuleKeyAccess
from ov_radio.services.crud.setting_service import SettingService


class Module:
    # Set by the registry from manifest.toml
    name: str
    version: str

    # Source types this module downloads, listed by /downloads/types; named by domain, e.g. ("youtube.com",)
    SOURCE_TYPES: tuple[str, ...] = ()

    # The ones that are only single downloads: there is nothing to sync in them, so playlists do not offer them
    SINGLE_SOURCE_TYPES: tuple[str, ...] = ()

    # The external ids the module writes, by domain (local and official_website have none): name -> {patterns, url, icon}, see
    # ExternalKey. Two modules declaring one key must declare it the same way, or both are switched off
    EXTERNAL_KEYS: dict[str, dict[str, Any]] = {}

    # A module that takes API keys: each key gets a switch for it, and self.api_keys finds the user of a key only when
    # the key has it switched on
    ACCEPTS_API_KEYS: bool = False

    @property
    def api_keys(self) -> ModuleKeyAccess:
        # Bound to the name the registry gave the module from its manifest
        return ModuleKeyAccess(self.name)

    @property
    def module_comments(self) -> ModuleCommentAccess:
        # Bound to the name the registry gave the module from its manifest
        return ModuleCommentAccess(self.name)

    # The own folder of the module inside the work folder, work_dir/modules/<name>; the module creates it when it needs it
    def get_work_dir(self) -> Path:
        return Path(get_settings().work_dir) / "modules" / self.name

    # Routes of the module, mounted by the app at its root when it starts. While the module is off they answer 404,
    # and a route that clashes with one of the core or of another module stops the start
    def build_routers(self) -> list[APIRouter]:
        return []

    async def register_module_settings(self, setting_service: SettingService) -> None:
        pass

    async def start_module(self) -> None:
        pass

    async def stop_module(self) -> None:
        pass

    # The fields of the ref of a source type, drawn by the front like the settings: [{key, type, default, required,
    # choices, minimum, maximum}], type being string, int, float, bool, list or files (a list of {id, name} of finished
    # uploads, see /uploads). Their texts are in the locales of the
    # front at moduleSettings.<module>.refs.<key>
    def list_ref_fields(self, source_type: str) -> list[dict[str, Any]]:
        return []

    # Raises InvalidRefError when the ref of a source of its type cannot be downloaded, before anything is saved
    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        pass

    # Modules work only with the database, through the services and repositories built on the session. An unsure
    # downloader leaves what it believes (artists, album...) in info_hint; a trusted one saves them with their services.
    # The source has type, ref and options: the ref holds the fields of list_ref_fields, already checked. It answers False when the source is not its own, True when it is and has nothing new, or its songs, saved
    # and in source order, each with whether it was downloaded just now. All the songs go to the playlist; only the ones
    # downloaded just now go to meta. The file_status is the module's: DOWNLOADING while it works on a song, PENDING once
    # the file is staged (downloaded), FAILED when it could not, also before it raises. A song of its own it finds FAILED
    # it downloads again; one with deleted_at the user removed, so it neither downloads nor yields it. Saving a new song
    # can hand back one that already had its external id, untouched: the module looks at its state before downloading.
    # An InvalidRefError ends the work at once, without the retries of other errors
    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        raise NotImplementedError

    # The module gets every id of the work, whatever their state, and decides itself which ones it has to do. It reads
    # the songs itself through SongService when it needs them, so it never works on an old copy. It saves what it changes
    # through the services and sets the info_status (TAGGED, FAILED, UNSURE) of the songs it touched. The info_status is
    # TAGGED, UNSURE (it looked and is not sure) or FAILED (only when something failed). What it wants to tell of a song
    # goes in module_comments under its own name. block_meta says the user wants no metadata module to write into the song;
    # the module gets its id anyway and skips it itself, and a skipped song is done, not failed. No lock of the database
    # is held while waiting for the internet. It answers the songs that failed, by id, with the error; the others are
    # done. An exception fails the whole pack. The failed songs come back in a new work, to this module and the ones
    # after it
    async def process_songs(self, song_ids: list[int], session: AsyncSession, settings: dict[str, Any]) -> dict[int, str]:
        raise NotImplementedError

    # Downloads one song again from its external id of the provider, one of the EXTERNAL_KEYS of the module, as
    # download_source does with a song of its own it finds FAILED: DOWNLOADING while it works, then PENDING with the new
    # file staged, answering the song as saved. A failure leaves it FAILED with why in the comment of the module, and is
    # raised: a PermanentError when trying again cannot fix it. The new file is placed like any other, and the one it
    # replaces goes to the trash
    async def download_song(self, song: Song, provider: str, external_id: str, session: AsyncSession, cache_dir: Path,
                            settings: dict[str, Any]) -> Song:
        raise NotImplementedError

    def has_download(self) -> bool:
        return type(self).download_source is not Module.download_source

    def has_song_download(self) -> bool:
        return type(self).download_song is not Module.download_song

    def has_meta(self) -> bool:
        return type(self).process_songs is not Module.process_songs
