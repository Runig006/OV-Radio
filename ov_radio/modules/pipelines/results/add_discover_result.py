from dataclasses import dataclass
from typing import Any


@dataclass
class AddDiscoverResult:
    # The songs the discover put at the end of the queue of the radio, in the order it put them
    song_ids: list[int]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "AddDiscoverResult":
        return cls(song_ids=list(payload["song_ids"]))

    def to_payload(self) -> dict[str, Any]:
        return {
            "song_ids": list(self.song_ids),
        }
