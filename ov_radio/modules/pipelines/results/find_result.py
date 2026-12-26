from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class FindResult:
    # The song of the library that is the wanted one, here or failed and to download again; or, when the library has
    # none, the song a finder found of it, from a source a download module takes. Neither: nobody found it, or the song
    # found is in the trash or missing
    song_id: int | None
    found: FoundSource | None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "FindResult":
        found = None
        if payload["found"] is not None:
            found = FoundSource(
                wanted=SongHint.from_payload(payload["found"]["wanted"]),
                hint=SongHint.from_payload(payload["found"]["hint"]),
                source=payload["found"]["source"],
            )
        return cls(
            song_id=payload["song_id"],
            found=found,
        )

    def to_payload(self) -> dict[str, Any]:
        found = None
        if self.found is not None:
            found = {
                "wanted": self.found.wanted.to_payload(),
                "hint": self.found.hint.to_payload(),
                "source": self.found.source,
            }
        return {
            "song_id": self.song_id,
            "found": found,
        }
