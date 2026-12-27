from dataclasses import dataclass
from typing import Any


@dataclass
class MetaPayload:
    # What a meta is asked: a pack of songs and the modules to run on them, empty for every running meta module
    song_ids: list[int]
    modules: list[str]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "MetaPayload":
        return cls(
            song_ids=list(payload["song_ids"]),
            modules=list(payload["modules"]),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "song_ids": list(self.song_ids),
            "modules": list(self.modules),
        }
