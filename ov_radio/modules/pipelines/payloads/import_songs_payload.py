from dataclasses import dataclass
from typing import Any

from ov_radio.modules.pipelines.results.import_result import ImportResult


@dataclass
class ImportSongsPayload:
    # What an import of songs of the library is asked: the songs to download and the user whose accounts the downloads
    # use. On its way it keeps its step and, when a download failed for good, the result it got
    song_ids: list[int]
    account_user_id: int | None
    step: str | None = None
    result: ImportResult | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ImportSongsPayload":
        result = None
        if payload.get("result") is not None:
            result = ImportResult.from_payload(payload["result"])
        return cls(
            song_ids=list(payload["song_ids"]),
            account_user_id=payload["account_user_id"],
            step=payload.get("step"),
            result=result,
        )

    def to_payload(self) -> dict[str, Any]:
        # What the import keeps on its way is written once it has it
        payload: dict[str, Any] = {
            "song_ids": list(self.song_ids),
            "account_user_id": self.account_user_id,
        }
        if self.step is not None:
            payload["step"] = self.step
        if self.result is not None:
            payload["result"] = self.result.to_payload()
        return payload
