from dataclasses import dataclass
from typing import Any

from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class ImportSourcePayload:
    # What an import of a source is asked: the source {type, ref, options}, the origin of its songs, what the core
    # believes the song of the source is (None when the user gave the source) and the user whose accounts the download
    # uses. On its way it keeps its step and, when its download failed for good, the result it got
    source: dict[str, Any]
    origin: int
    hint: SongHint | None
    account_user_id: int | None
    step: str | None = None
    result: ImportResult | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ImportSourcePayload":
        hint = None
        if payload.get("hint") is not None:
            hint = SongHint.from_payload(payload["hint"])
        result = None
        if payload.get("result") is not None:
            result = ImportResult.from_payload(payload["result"])
        return cls(
            source=payload["source"],
            origin=payload["origin"],
            hint=hint,
            account_user_id=payload["account_user_id"],
            step=payload.get("step"),
            result=result,
        )

    def to_payload(self) -> dict[str, Any]:
        # What the import keeps on its way is written once it has it
        hint = None
        if self.hint is not None:
            hint = self.hint.to_payload()
        payload: dict[str, Any] = {
            "source": self.source,
            "origin": self.origin,
            "hint": hint,
            "account_user_id": self.account_user_id,
        }
        if self.step is not None:
            payload["step"] = self.step
        if self.result is not None:
            payload["result"] = self.result.to_payload()
        return payload
