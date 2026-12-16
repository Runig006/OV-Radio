from dataclasses import dataclass
from typing import Any

from ov_radio.memory_models.song_info import SongInfo


@dataclass(frozen=True, slots=True)
class YoutubeEntry:
    # One video of a listing. key is the video id (what dedups songs); available is False for private or deleted ones,
    # which are never downloaded.
    key: str
    ref: dict[str, Any]
    info: SongInfo
    available: bool
