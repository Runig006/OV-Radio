from dataclasses import dataclass, field


@dataclass
class MissingCovers:
    # The albums that lack a cover, with their MusicBrainz id, and the songs each one belongs to
    album_mbids: dict[int, str] = field(default_factory=dict)
    song_ids_by_album_id: dict[int, list[int]] = field(default_factory=dict)
