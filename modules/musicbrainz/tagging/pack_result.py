from dataclasses import dataclass, field

from ..matching.recording_info import RecordingInfo


@dataclass
class PackResult:
    # What identifying a pack found: the infos, the doubts of the songs not sure, and the error text of each song that
    # failed
    infos_by_song_id: dict[int, RecordingInfo] = field(default_factory=dict)
    doubts_by_song_id: dict[int, str] = field(default_factory=dict)
    error_by_song_id: dict[int, str] = field(default_factory=dict)
