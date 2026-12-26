from dataclasses import dataclass
from typing import Any


@dataclass
class SyncSourceResult:
    # The songs the source wrote into its playlist, in its order
    song_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SyncSourceResult":
        return cls(song_ids=list(payload["song_ids"]))

    def to_payload(self) -> dict[str, Any]:
        return {
            "song_ids": list(self.song_ids),
        }
