from dataclasses import dataclass
from typing import Any


@dataclass
class SongDownloadResult:
    # Of the songs of the work: downloaded now, here already without a download, failed in the module that took them
    # with why, and dropped because they are gone, in the trash or no module took them
    downloaded_ids: list[int]
    here_ids: list[int]
    failed: dict[int, str]
    dropped_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SongDownloadResult":
        failed = {}
        for song_id, error in payload["failed"].items():
            failed[int(song_id)] = error
        return cls(
            downloaded_ids=list(payload["downloaded_ids"]),
            here_ids=list(payload["here_ids"]),
            failed=failed,
            dropped_ids=list(payload["dropped_ids"]),
        )

    def to_payload(self) -> dict[str, Any]:
        failed = {}
        for song_id, error in self.failed.items():
            failed[str(song_id)] = error
        return {
            "downloaded_ids": list(self.downloaded_ids),
            "here_ids": list(self.here_ids),
            "failed": failed,
            "dropped_ids": list(self.dropped_ids),
        }
