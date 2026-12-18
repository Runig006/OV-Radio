from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import Song
from ov_radio.modules.module import Module

from .local_reference import LocalReference
from .local_songs import LocalSongs


class LocalModule(Module):
    # Audio files of the user, uploaded with /uploads
    SOURCE_TYPES = ("local",)
    SINGLE_SOURCE_TYPES = ("local",)
    EXTERNAL_KEYS = {
        "local": {
            "patterns": [
                "^(?P<md5>[0-9a-f]{32})$",
            ],
        },
    }

    def __init__(self) -> None:
        self.reference = LocalReference()

    # region Module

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

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        self.check_ref(source["type"], source["ref"])
        upload_ids = self.reference.read_upload_ids(source["ref"])
        songs = LocalSongs(session, cache_dir, self.name)
        return songs.iterate_songs(upload_ids)

    # endregion
