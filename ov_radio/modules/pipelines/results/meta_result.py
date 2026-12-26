from dataclasses import dataclass
from typing import Any


@dataclass
class MetaResult:
    # The songs that failed, by module name, with why, each as the song it is after the merges of the work
    failed: dict[str, dict[int, str]]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "MetaResult":
        failed = {}
        for module_name, errors in payload["failed"].items():
            failed[module_name] = {}
            for song_id, error in errors.items():
                failed[module_name][int(song_id)] = error
        return cls(failed=failed)

    def to_payload(self) -> dict[str, Any]:
        failed = {}
        for module_name, errors in self.failed.items():
            failed[module_name] = {}
            for song_id, error in errors.items():
                failed[module_name][str(song_id)] = error
        return {
            "failed": failed,
        }
