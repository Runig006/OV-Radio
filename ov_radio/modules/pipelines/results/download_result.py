from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.imported_song import ImportedSong


@dataclass
class DownloadResult:
    # Every song of the source, in its order, with its first external id, and the ones downloaded for it, the ones of
    # earlier attempts too
    songs: list[ImportedSong]
    downloaded_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "DownloadResult":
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
