from dataclasses import dataclass
from typing import Any


@dataclass
class SuggestPayload:
    # What a suggest is asked: the module that suggests, the songs of the library it starts from, how many songs it
    # gives at most and the user whose own account the module gets, None for no account of any user
    module: str
    seed_ids: list[int]
    limit: int
    account_user_id: int | None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SuggestPayload":
        return cls(
            module=payload["module"],
            seed_ids=list(payload["seed_ids"]),
            limit=payload["limit"],
            account_user_id=payload["account_user_id"],
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "seed_ids": list(self.seed_ids),
            "limit": self.limit,
            "account_user_id": self.account_user_id,
        }
