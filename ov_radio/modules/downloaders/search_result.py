from dataclasses import dataclass
from typing import Any

from ov_radio.memory_models.song_info import SongInfo


@dataclass(frozen=True, slots=True)
class SearchResult:
    # ref is what the Downloader turns into a download (it is persisted and comes out through the API, so never an expiring token)
    ref: dict[str, Any]
    info: SongInfo
