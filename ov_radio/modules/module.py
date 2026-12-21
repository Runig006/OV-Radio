from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.models.song import Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.access.module_key_access import ModuleKeyAccess
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.services.crud.setting_service import SettingService


class Module:
    # Set by the registry from manifest.toml
    name: str
    version: str

    # The texts of the module by locale, read by the registry from locales/<locale>.json of its folder; the front has
    # them under the name of the module. The keys: module_name, intro, settings.<key>, refs.<key> (label, help and
    # choices.<choice>) and externalKeys.<provider> (name, and key_types.<key_type> with label and fields.<field>)
    locales: dict[str, dict[str, Any]] = {}

    # Source types this module downloads, listed by /downloads/types; named by domain, e.g. ("youtube.com",)
    SOURCE_TYPES: tuple[str, ...] = ()

    # The ones that are only single downloads: there is nothing to sync in them, so playlists do not offer them
    SINGLE_SOURCE_TYPES: tuple[str, ...] = ()

    # The external ids the module declares, by provider name: each entry is {key_types: {<type>: {entities, fields, url}}, icon}.
    # Two modules declaring one provider must declare it the same way, or both are switched off.
    # Modules that declare EXTERNAL_KEYS must override both build_external_id and read_external_id.
    # Their texts are in the locales of the module.
    EXTERNAL_KEYS: dict[str, dict[str, Any]] = {}

    # A module that takes API keys: each key gets a switch for it, and self.api_keys finds the user of a key only when
    # the key has it switched on
    ACCEPTS_API_KEYS: bool = False

    # The methods a module must override to have each capability: the capability is there only when all of them are
    CAPABILITY_METHODS: dict[ModuleCapability, list[str]] = {
        ModuleCapability.DOWNLOAD: ["download_source"],
        ModuleCapability.SONG_SOURCE: ["build_song_source"],
        ModuleCapability.META: ["process_songs"],
        ModuleCapability.FIND: ["find_song_candidates", "pick_song_candidate"],
    }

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
    # module at refs.<key>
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
    # or REQUESTED it downloads again; one with deleted_at the user removed, so it neither downloads nor yields it. Saving a new song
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

    # Build an external id text from an object of fields for the given provider and key_type.
    # The module knows how to assemble the text from the dict values.
    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        raise NotImplementedError

    # Read an external id text back into a dict of fields for the given provider and key_type.
    # Must return a dict with exactly the fields declared for this key_type.
    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        raise NotImplementedError

    # The source (type, ref, options) that downloads again the song of that external id, one of the EXTERNAL_KEYS of the
    # module; the module finds that song REQUESTED and downloads it again
    def build_song_source(self, provider: str, key_type: str, external_id: str) -> dict[str, Any]:
        raise NotImplementedError

    # The search of one song by hand, for when the automatic one is not trusted. It is the same search and the same rules
    # as the automatic one, built from the song given (a temporary one may be given, never saved). Answers the candidates,
    # best first: the match of the automatic search first when there is one, then the rest in the order the service
    # answered, at most a limit of the module. Nothing is saved. A song it cannot search raises ValueError
    async def find_song_candidates(self, song: Song, settings: dict[str, Any]) -> list[SongCandidate]:
        raise NotImplementedError

    # The user chose one of the candidates of find_song_candidates: the module writes that external id into the song its
    # own way and leaves its info_status PENDING, so meta does the song again from it. The song is locked by the caller.
    # It raises ValueError when the external id cannot be the song's
    async def pick_song_candidate(self, song: Song, provider: str, key_type: str, external_id: str, session: AsyncSession,
                                  settings: dict[str, Any]) -> None:
        raise NotImplementedError

    # True when the class overrides every method of the capability, not only some of them
    def has_capability(self, capability: ModuleCapability) -> bool:
        for name in self.CAPABILITY_METHODS[capability]:
            if getattr(type(self), name) is getattr(Module, name):
                return False
        return True
