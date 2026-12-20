from typing import Any

from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.services.uploads.upload_store import get_upload_store

from .archive_reader import ArchiveReader
from .local_songs import has_audio


# The uploads a local ref points to: they must be finished, and hold audio or an archive with audio
class LocalReference:
    # region Uploads

    def check_ref(self, ref: dict[str, Any]) -> None:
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

    # endregion
