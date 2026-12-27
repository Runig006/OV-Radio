from dataclasses import dataclass
from typing import Any

from ov_radio.modules.pipelines.results.download_result import DownloadResult
from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class DownloadPayload:
    # What a download is asked: the source {type, ref, options}, the origin of its songs, what the core believes the
    # song of the source is (None when the user gave the source) and the user whose accounts the module uses before the
    # server's. On its way it keeps the result of the songs downloaded so far
    source: dict[str, Any]
    origin: int
    hint: SongHint | None
    account_user_id: int | None
    result: DownloadResult | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "DownloadPayload":
        hint = None
        if payload.get("hint") is not None:
            hint = SongHint.from_payload(payload["hint"])
        result = None
        if payload.get("result") is not None:
            result = DownloadResult.from_payload(payload["result"])
        return cls(
            source=payload["source"],
            origin=payload["origin"],
            hint=hint,
            account_user_id=payload["account_user_id"],
            result=result,
        )

    def to_payload(self) -> dict[str, Any]:
        # The result is written once the download has one
        hint = None
        if self.hint is not None:
            hint = self.hint.to_payload()
        payload: dict[str, Any] = {
            "source": self.source,
            "origin": self.origin,
            "hint": hint,
            "account_user_id": self.account_user_id,
        }
        if self.result is not None:
            payload["result"] = self.result.to_payload()
        return payload
