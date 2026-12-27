from dataclasses import dataclass
from typing import Any

from ov_radio.modules.pipelines.results.song_download_result import SongDownloadResult


@dataclass
class SongDownloadPayload:
    # What a download of songs is asked: the songs still to do, a pack of them, and the user whose accounts the modules
    # use before the server's. On its way it keeps the result of the songs that ended
    song_ids: list[int]
    account_user_id: int | None
    result: SongDownloadResult | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SongDownloadPayload":
        result = None
        if payload.get("result") is not None:
            result = SongDownloadResult.from_payload(payload["result"])
        return cls(
            song_ids=list(payload["song_ids"]),
            account_user_id=payload["account_user_id"],
            result=result,
        )

    def to_payload(self) -> dict[str, Any]:
        # The result is written once the download has one
        payload: dict[str, Any] = {
            "song_ids": list(self.song_ids),
            "account_user_id": self.account_user_id,
        }
        if self.result is not None:
            payload["result"] = self.result.to_payload()
        return payload
