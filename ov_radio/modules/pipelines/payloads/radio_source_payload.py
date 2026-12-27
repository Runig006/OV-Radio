from dataclasses import dataclass
from typing import Any


@dataclass
class RadioSourcePayload:
    # What the load of a source into a radio is asked: the radio, the source {type, ref, options} and the user whose
    # accounts its import uses. On its way it keeps its step
    radio_id: int
    source: dict[str, Any]
    account_user_id: int | None
    step: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "RadioSourcePayload":
        return cls(
            radio_id=payload["radio_id"],
            source=payload["source"],
            account_user_id=payload["account_user_id"],
            step=payload.get("step"),
        )

    def to_payload(self) -> dict[str, Any]:
        # The step is written once the load has one
        payload: dict[str, Any] = {
            "radio_id": self.radio_id,
            "source": self.source,
            "account_user_id": self.account_user_id,
        }
        if self.step is not None:
            payload["step"] = self.step
        return payload
