from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class FindPayload:
    # What a find is asked: the song wanted, as its hint, and the user whose own accounts the finders get
    wanted: SongHint
    account_user_id: int | None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "FindPayload":
        return cls(
            wanted=SongHint.from_payload(payload["wanted"]),
            account_user_id=payload["account_user_id"],
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "wanted": self.wanted.to_payload(),
            "account_user_id": self.account_user_id,
        }
