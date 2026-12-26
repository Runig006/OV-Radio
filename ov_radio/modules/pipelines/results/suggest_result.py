from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class SuggestResult:
    # The songs the module suggested, in its order and without repeats
    hints: list[SongHint]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SuggestResult":
        hints = []
        for stored in payload["hints"]:
            hints.append(SongHint.from_payload(stored))
        return cls(hints=hints)

    def to_payload(self) -> dict[str, Any]:
        return {
            "hints": [hint.to_payload() for hint in self.hints],
        }
