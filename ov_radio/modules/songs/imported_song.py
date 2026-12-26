from dataclasses import dataclass
from typing import Any


@dataclass
class ImportedSong:
    # A song an import brought, as its results hand it on: its id then, and its first external id {provider, key_type,
    # external_id}, which finds it again once a merge took it into another song; none for a song known by its id only
    song_id: int
    external_id: dict[str, str] | None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ImportedSong":
        external_id = None
        if payload["external_id"] is not None:
            external_id = dict(payload["external_id"])
        return cls(
            song_id=payload["song_id"],
            external_id=external_id,
        )

    def to_payload(self) -> dict[str, Any]:
        external_id = None
        if self.external_id is not None:
            external_id = dict(self.external_id)
        return {
            "song_id": self.song_id,
            "external_id": external_id,
        }
