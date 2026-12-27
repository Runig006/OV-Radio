from dataclasses import dataclass
from typing import Any


@dataclass
class SyncSourcePayload:
    # What a sync of a source is asked: its playlist and the user whose accounts its import uses; the source is the one
    # of the source_id of the work. On its way it keeps its step
    playlist_id: int
    account_user_id: int | None
    step: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SyncSourcePayload":
        return cls(
            playlist_id=payload["playlist_id"],
            account_user_id=payload["account_user_id"],
            step=payload.get("step"),
        )

    def to_payload(self) -> dict[str, Any]:
        # The step is written once the sync has one
        payload: dict[str, Any] = {
            "playlist_id": self.playlist_id,
            "account_user_id": self.account_user_id,
        }
        if self.step is not None:
            payload["step"] = self.step
        return payload
