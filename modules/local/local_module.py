from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import Song
from ov_radio.modules.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.services.uploads.upload_store import get_upload_store

from .archive_reader import ArchiveReader
from .local_songs import LocalSongs, has_audio


# Audio files of the user, uploaded with /uploads
class LocalModule(Module):
    SOURCE_TYPES = ("local",)
    SINGLE_SOURCE_TYPES = ("local",)

    def list_ref_fields(self, source_type: str) -> list[dict[str, Any]]:
        files_field = {
            "key": "files",
            "type": "files",
            "default": None,
            "required": True,
        }
        return [files_field]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        store = get_upload_store()
        for upload_id in self.read_upload_ids(ref):
            try:
                upload = store.find_finished_upload(upload_id)
            except (LookupError, ValueError) as error:
                raise InvalidRefError(str(error)) from error
            path = store.get_path(upload_id)
            reader = ArchiveReader(path, upload["file_name"])
            if reader.is_archive():
                reader.check()
            elif not has_audio(path):
                raise InvalidRefError(f"{upload['file_name']} has no audio")

    async def download_source(self, source: dict[str, Any], origin: int, session: AsyncSession, cache_dir: Path,
                              settings: dict[str, Any]) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
        self.check_ref(source["type"], source["ref"])
        upload_ids = self.read_upload_ids(source["ref"])
        songs = LocalSongs(session, cache_dir, self.name)
        return songs.iterate_songs(upload_ids)

    def read_upload_ids(self, ref: dict[str, Any]) -> list[str]:
        files = ref.get("files")
        if not isinstance(files, list) or not files:
            raise InvalidRefError("No files to add")
        upload_ids = []
        for entry in files:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                raise InvalidRefError("No files to add")
            upload_ids.append(entry["id"])
        return upload_ids
