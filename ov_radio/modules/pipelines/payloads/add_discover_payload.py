from dataclasses import dataclass
from typing import Any


@dataclass
class AddDiscoverPayload:
    # What a discover is asked: its radio, how many songs to add, the module that suggests, the user whose own accounts
    # the suggest gets and the one whose own accounts the finds and the imports get. On its way it keeps its step and,
    # after the queue step, the songs in the queue already and the keys of the finds whose songs are imported
    radio_id: int
    count: int
    module: str
    suggest_account_user_id: int | None
    account_user_id: int | None
    step: str | None = None
    song_ids: list[int] | None = None
    importing_find_keys: list[str] | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "AddDiscoverPayload":
        song_ids = None
        if payload.get("song_ids") is not None:
            song_ids = list(payload["song_ids"])
        importing_find_keys = None
        if payload.get("importing_find_keys") is not None:
            importing_find_keys = list(payload["importing_find_keys"])
        return cls(
            radio_id=payload["radio_id"],
            count=payload["count"],
            module=payload["module"],
            suggest_account_user_id=payload["suggest_account_user_id"],
            account_user_id=payload["account_user_id"],
            step=payload.get("step"),
            song_ids=song_ids,
            importing_find_keys=importing_find_keys,
        )

    def to_payload(self) -> dict[str, Any]:
        # What the discover keeps on its way is written once it has it
        payload: dict[str, Any] = {
            "radio_id": self.radio_id,
            "count": self.count,
            "module": self.module,
            "suggest_account_user_id": self.suggest_account_user_id,
            "account_user_id": self.account_user_id,
        }
        if self.step is not None:
            payload["step"] = self.step
        if self.song_ids is not None:
            payload["song_ids"] = list(self.song_ids)
        if self.importing_find_keys is not None:
            payload["importing_find_keys"] = list(self.importing_find_keys)
        return payload
