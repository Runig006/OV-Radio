from dataclasses import dataclass
from typing import Any


@dataclass
class RadioSourceResult:
    # The songs of the source that went to the end of the queue of the radio, in its order
    song_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "RadioSourceResult":
        return cls(song_ids=list(payload["song_ids"]))

    def to_payload(self) -> dict[str, Any]:
        return {
            "song_ids": list(self.song_ids),
        }
