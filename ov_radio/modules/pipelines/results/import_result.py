from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.imported_song import ImportedSong


@dataclass
class ImportResult:
    # Every song of the import, in its order, with its first external id when its download read it, and the ones
    # downloaded for it. Meta may merge them later: whoever writes them finds them as they are by those ids
    songs: list[ImportedSong]
    downloaded_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ImportResult":
        songs = []
        for stored in payload["songs"]:
            songs.append(ImportedSong.from_payload(stored))
        return cls(
            songs=songs,
            downloaded_ids=list(payload["downloaded_ids"]),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "songs": [song.to_payload() for song in self.songs],
            "downloaded_ids": list(self.downloaded_ids),
        }
