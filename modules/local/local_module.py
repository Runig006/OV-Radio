from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall

from .local_finder import LocalFinder
from .local_reference import LocalReference
from .local_songs import LocalSongs


class LocalModule(Module):
    # Audio files of the user, uploaded with /uploads
    SOURCE_TYPES = ("local",)
    SINGLE_SOURCE_TYPES = ("local",)
    EXTERNAL_KEYS = {
        "local": {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["md5"],
                },
            },
        },
    }

    def __init__(self) -> None:
        self.reference = LocalReference()

    # region Module

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # The id is the md5 of the file
        return values["md5"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"md5": external_id}

    def list_ref_fields(self, source_type: str) -> list[dict[str, Any]]:
        files_field = {
            "key": "files",
            "type": "files",
            "default": None,
            "required": True,
        }
        return [files_field]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        self.reference.check_ref(ref)

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleCall,
                              cache_dir: Path) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        self.check_ref(source["type"], source["ref"])
        upload_ids = self.reference.read_upload_ids(source["ref"])
        songs = LocalSongs(call.session, cache_dir, self.name)
        return songs.iterate_songs(upload_ids)

    async def find_song(self, wanted: Song, expires_at: datetime | None, call: ModuleCall) -> Song | None:
        # The library only finds what it has, so it never saves a song nor sets expires_at
        return await LocalFinder(call.session).find_song(wanted)

    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        return await LocalFinder(call.session).list_found_songs(wanted)

    async def add_found_song(self, found: Song, call: ModuleCall) -> Song:
        # A song of the library is the one it already has
        return await LocalFinder(call.session).add_found_song(found)

    # endregion
