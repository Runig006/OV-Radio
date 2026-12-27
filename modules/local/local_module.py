from collections.abc import AsyncIterator
from typing import Any, Literal

from ov_radio.models.song import Song
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService

from .local_reference import LocalReference
from .local_songs import LocalSongs


class LocalModule(Module):
    # Audio files of the user, uploaded with /uploads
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

    def list_resources_forms(self) -> list[dict[str, Any]]:
        files_field = {
            "key": "files",
            "type": "files",
            "default": None,
            "required": True,
        }
        form = {
            "type": "local",
            "fields": [files_field],
        }
        return [form]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        self.reference.check_ref(ref)

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        # The files are the user's own: the hint of a finder never comes with a source of uploads
        try:
            self.reference.check_ref(source["ref"])
        except InvalidRefError:
            return False
        upload_ids = self.reference.read_upload_ids(source["ref"])
        songs = LocalSongs(context.session, context.get_cache_dir(), self.name)
        return songs.iterate_songs(upload_ids)

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        # Songs of the library, never one to download: of the artists of the seeds first, then of their genres. Each hint
        # has the md5 of the file of its song, so the core finds that song in the library
        hints = []
        for song in await SongService(context.session).find_similar_songs(seed_ids, limit):
            hints.append(SongHint.from_song(song))
        return hints

    # endregion
