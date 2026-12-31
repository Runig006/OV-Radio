from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter

from ov_radio.config import get_settings
from ov_radio.models.song import Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.access.module_key_access import ModuleKeyAccess
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.setting_service import SettingService


class Module:
    # Set by the registry from manifest.toml
    name: str
    version: str

    # The texts of the module by locale, read by the registry from locales/<locale>.json of its folder; the front has
    # them under the name of the module. The keys: module_name, intro, settings.<key>, refs.<key> (label, help and
    # choices.<choice>) and externalKeys.<provider> (name, and key_types.<key_type> with label and fields.<field>)
    locales: dict[str, dict[str, Any]] = {}

    # The external ids the module declares, by provider name: each entry is {key_types: {<type>: {entities, fields, url}}, icon}.
    # A module declares only the key types it uses, and the provider has the key types of all its modules. Two modules that
    # declare one provider give it the same icon and the key types both declare the same way; the one that comes later, by
    # priority and then by name, fails to load otherwise. The first module that declares a key type builds and reads its
    # ids, and the texts of the key type are in its locales; the name of the provider is in the ones of the first module
    # that declares the provider. Modules that declare EXTERNAL_KEYS must override both build_external_id and read_external_id
    EXTERNAL_KEYS: dict[str, dict[str, Any]] = {}

    # The providers whose external ids its meta reads, e.g. ("musicbrainz.org",): it runs after the modules that declare
    # them, only with the songs that have them. A provider nobody declares, or two modules that require each other's,
    # fail the load
    REQUIRES: tuple[str, ...] = ()

    # A module that takes API keys: each key gets a switch for it, and self.api_keys finds the user of a key only when
    # the key has it switched on
    ACCEPTS_API_KEYS: bool = False

    # The external accounts the module can use, each a class of its own. Their names are unique among the modules, each has
    # scopes, and the module that has them fails to load otherwise. The core keeps them, draws their screen and chooses
    # the one each call gets, in ModuleContext.accounts by name. Their texts are in the locales of the module at accounts.<name>
    ACCOUNTS: tuple[type[ExternalAccount], ...] = ()

    # The NAME of the account its downloads use, one of ACCOUNTS: the blocks of the module are kept by it, so what a
    # service refuses one account does not stop the others
    DOWNLOAD_ACCOUNT: str | None = None

    # The methods a module must override to have each capability: the capability is there only when all of them are
    CAPABILITY_METHODS: dict[ModuleCapability, list[str]] = {
        ModuleCapability.DOWNLOAD_SOURCE: ["list_resources_forms", "download_source"],
        ModuleCapability.DOWNLOAD_SONG: ["download_songs"],
        ModuleCapability.ADD_META: ["process_songs"],
        ModuleCapability.IDENTIFY_SONG: ["find_song_candidates", "pick_song_candidate"],
        ModuleCapability.FIND_SONG: ["find_song_sources"],
        ModuleCapability.SUGGEST: ["suggest_songs"],
        ModuleCapability.LIST_DISCOGRAPHY: ["list_artist_albums", "list_album_songs"],
        ModuleCapability.ROUTES: ["build_routers"],
        ModuleCapability.OUTPUT: ["sync_radio"],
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

    # Start of the module, the context holds the settings of the module and its session only lives while the start runs:
    # a module copies what it needs and never keeps context.session
    async def start_module(self, context: ModuleContext) -> None:
        pass

    async def stop_module(self) -> None:
        pass

    # The sources the module downloads, one form for each: [{type, fields}]. The type is the domain when there is one,
    # e.g. "youtube.com", and other modules can have it too. The fields are the ones of the ref, drawn by the front like the
    # settings: [{key, type, default, required, choices, minimum, maximum}], type being string, int, float, bool, list or
    # files (a list of {id, name} of finished uploads, see /uploads). Their texts are in the locales of the module at
    # refs.<key>
    def list_resources_forms(self) -> list[dict[str, Any]]:
        return []

    # The types of the forms, each once
    def list_source_types(self) -> list[str]:
        source_types = []
        for form in self.list_resources_forms():
            if form["type"] not in source_types:
                source_types.append(form["type"])
        return source_types

    # The options of a speaker of the module that its user sets, one field each: [{key, type, default, required, choices,
    # minimum, maximum}], as the fields of list_resources_forms but the type is only int, float, bool or string (a string
    # with choices is a select). They are saved with the speaker, in its options. Their texts are in the locales of the
    # module at devices.<key> (label, help and choices.<choice>)
    def list_device_fields(self) -> list[dict[str, Any]]:
        return []

    # Raises InvalidRefError, with why, when the ref of a source of one of its types is not for this module. It is asked
    # before anything is saved, and the ref can be the one of the form of another module with the same type
    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        pass

    # Every method that works for a call gets a ModuleContext: its session, the settings of the module, its accounts and, in
    # a download, the cache dir of the flow. Modules work only with the database, through the services and repositories
    # built on the session. A song of the library comes as its id, and the module reads what it needs of it itself through
    # SongService, so it never works on an old copy; a song that is not in the database, or what is searched, comes as a
    # SongHint. No lock of the database is held while waiting for the internet

    # The source has type, ref and options, the type being one of its forms. The modules with that type are asked by
    # priority until one brings every song: one that answers False, fails or is refused by its service leaves the source
    # to the next one, and so does one that leaves songs FAILED. The hint is what the core believes the song of a source
    # of one song is, from the finder that found it, None when the user gave the source; a downloader that saves that song
    # new may name it by the hint instead of what its service says. An unsure downloader leaves what it believes
    # (artists, album...) in info_hint; a trusted one saves them with their services. It answers False when it does not
    # take the ref, or its songs, saved and in source order, each with whether it was downloaded just now. All the songs
    # go to the playlist; only the ones downloaded just now go to meta. The file_status is the module's: DOWNLOADING
    # while it works on a song, PENDING once the file is staged (downloaded), FAILED when it could not, also before it
    # raises. A song of its own it finds FAILED or REQUESTED it downloads again; one with deleted_at the user removed, so
    # it neither downloads nor yields it. Saving a new song always creates a row: the module looks for its own songs by
    # external id before it saves a new one. When no other module takes the source, an InvalidRefError ends the work at
    # once, without the retries of other errors
    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        raise NotImplementedError

    # The songs it is given all carry an external id of a key type the module declares: it downloads them whatever their
    # file_status, because it was asked to, and yields each one it downloaded, with whether it was downloaded just now
    # (False: it failed). The file_status rules are the ones of download_source; a song deleted meanwhile is not yielded.
    # One song that fails does not stop the others: it is saved FAILED with why in its module comment and yielded with
    # False, and the next module that declares one of its key types is asked for it, as it is for the songs not yielded. Only
    # a refusal of the whole service raises (ModuleBlockedError). It is an async generator
    def download_songs(self, song_ids: list[int], context: ModuleContext) -> AsyncIterator[tuple[Song, bool]]:
        raise NotImplementedError

    # The module gets every id of the work, whatever their state, and decides itself which ones it has to do. It saves
    # what it changes through the services and sets the info_status (TAGGED, FAILED, UNSURE) of the songs it touched.
    # The info_status is TAGGED, UNSURE (it looked and is not sure) or FAILED (only when something failed). What it
    # wants to tell of a song goes in module_comments under its own name. block_meta says the user wants no metadata
    # module to write into the song; the module gets its id anyway and skips it itself, and a skipped song is done, not
    # failed. It answers the songs that failed, by id, with the error, and the songs it merged into another one, by id,
    # with the one that stays; the others are done. An exception fails the whole pack. The modules after it get the
    # songs that stay
    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        raise NotImplementedError

    # Build an external id text from an object of fields for the given provider and key_type.
    # The module knows how to assemble the text from the dict values.
    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        raise NotImplementedError

    # Read an external id text back into a dict of fields for the given provider and key_type.
    # Must return a dict with exactly the fields declared for this key_type.
    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        raise NotImplementedError

    # The search of one song of the library by hand, for when the automatic one is not trusted. It is the same search and
    # the same rules as the automatic one, built from the song; what the user wrote in written replaces what the song has,
    # and an empty written searches as the automatic search does. Answers the candidates, best first: the match of the
    # automatic search first when there is one, then the rest in the order the service answered, at most a limit of the
    # module. Nothing is saved. A song it cannot search raises ValueError
    async def find_song_candidates(self, song_id: int, written: SongHint, context: ModuleContext) -> list[SongCandidate]:
        raise NotImplementedError

    # The user chose one of the candidates of find_song_candidates: the module locks the song, writes that candidate into
    # it its own way and leaves its info_status PENDING, so meta does the song again from it. It raises ValueError when the
    # candidate cannot be the song's
    async def pick_song_candidate(self, song_id: int, candidate: SongCandidate, context: ModuleContext) -> None:
        raise NotImplementedError

    # The search of the songs the app wants, for the autodiscover and for the search by hand. For each wanted hint it
    # answers the songs it found, best first: what it believes each one is, as a hint with the external ids it has, and the
    # source a download module takes it from. The finder does not decide which one is the song, the core does; nor does it
    # need to download them: the core leaves out the sources no download module takes. It saves nothing
    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        raise NotImplementedError

    # The songs the module would like to hear after the seeds, the seeds being songs of the library, for the autodiscover of
    # a radio. It answers at most limit hints, in the order it chooses and without the seeds, with their title, variant,
    # duration, artists and the external ids it knows, and the md5 of the file of a song of the library, so the core finds
    # each one in the library or through the finders. It saves nothing
    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        raise NotImplementedError

    # The albums of an artist of the library, the ones its service knows: its own albums and EPs, without lives,
    # compilations, soundtracks or remixes. It answers them the newest first, as hints with the title, the artists, the
    # year and the external ids it knows; an artist it does not know answers none. The core leaves out the albums the
    # library has. It saves nothing
    async def list_artist_albums(self, artist_id: int, context: ModuleContext) -> list[AlbumHint]:
        raise NotImplementedError

    # The songs of an album, one of the library as a hint of it or one list_artist_albums answered, in the order of the
    # album: as hints with the title, the artists, the album, the duration and the external ids it knows. An album it does
    # not know answers none. The core leaves out the songs the library has. It saves nothing
    async def list_album_songs(self, album: AlbumHint, context: ModuleContext) -> list[SongHint]:
        raise NotImplementedError

    # The speakers of the module that sound one radio, the whole wanted state and not a change: the same call twice does
    # nothing new. devices are all the speakers of the module in that radio, because they must sound together, each as
    # {device_key, volume, options}, the volume being None while it is not known (the speaker keeps its own), and options
    # having every key of list_device_fields, with the value the user saved or the default of the field; an empty list is
    # stop. A speaker sounds one radio at most: one that comes in the call of a radio leaves any other it was in, whose own
    # call may come later. playback is what RadioPlayer answers for the radio
    # (type, song_id, position, is_paused, duration, started_at, server_time, next), None when the radio is gone. It must
    # return quickly: the module sends the audio in tasks of its own. It finds its speakers by itself, in start_module and
    # stop_module, and tells the DeviceHub of each one it finds, loses or hears a volume from, saved
    # or not. It connects only to the ones that come here: the user saved those. The DeviceHub also answers what a radio
    # sounds now, and its clock
    async def sync_radio(self, radio_id: int, devices: list[dict[str, Any]], playback: dict[str, Any] | None,
                         context: ModuleContext) -> None:
        raise NotImplementedError

    # The id of the account its downloads use in the call, None when it has none: the key of its blocks
    def find_download_account_id(self, context: ModuleContext) -> int | None:
        if self.DOWNLOAD_ACCOUNT is None:
            return None
        account = context.accounts[self.DOWNLOAD_ACCOUNT]
        if account is None:
            return None
        return account.account_id

    # True when the class overrides every method of the capability, not only some of them
    def has_capability(self, capability: ModuleCapability) -> bool:
        for name in self.CAPABILITY_METHODS[capability]:
            if getattr(type(self), name) is getattr(Module, name):
                return False
        return True
