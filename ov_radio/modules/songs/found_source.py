from dataclasses import dataclass
from typing import Any

from ov_radio.modules.songs.song_hint import SongHint


@dataclass
class FoundSource:
    # A song a finder found for one of the songs it was asked for: that wanted hint, the very object it was given, what the
    # finder believes the found song is, and the source {type, ref} a download module takes it from
    wanted: SongHint
    hint: SongHint
    source: dict[str, Any]
