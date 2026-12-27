from dataclasses import dataclass, field
from typing import Any

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId

# Seconds two durations of the same song may differ
DURATION_TOLERANCE_SECONDS = 5


@dataclass
class SongHint:
    # A song in memory, never saved: what a module believes a song is. It goes between the modules and in the payload of a
    # work; as the info_hint JSON of a song only title, artists, album, release_date and isrc are stored, the ones with a
    # value
    title: str | None = None
    artists: list[str] = field(default_factory=list)
    album: str | None = None
    release_date: str | None = None
    isrc: str | None = None

    # Of the song itself, never in info_hint; duration in seconds, external ids of the services it may be found by. The md5
    # of its file only for a song of the library: the same md5 is the same file
    variant: str | None = None
    duration: float | None = None
    external_ids: list[SongExternalId] = field(default_factory=list)
    md5: str | None = None

    @classmethod
    def from_info_hint(cls, info_hint: dict[str, Any] | None) -> "SongHint":
        # A song without info_hint has an empty hint
        stored = info_hint or {}
        return cls(
            title=stored.get("title") or None,
            artists=list(stored.get("artists") or []),
            album=stored.get("album") or None,
            release_date=stored.get("release_date") or None,
            isrc=stored.get("isrc") or None,
        )

    @classmethod
    def from_song(cls, song: Song) -> "SongHint":
        # A song of the library as a hint, with its artists, albums and external ids loaded: its own artists and album, else
        # the ones its info_hint guesses
        stored = cls.from_info_hint(song.info_hint)
        artists = []
        for artist_song in song.artist_songs:
            artists.append(artist_song.artist.name)
        if not artists:
            artists = stored.artists
        album = stored.album
        primary_album = song.get_primary_album()
        if primary_album is not None:
            album = primary_album.name
        external_ids = []
        for stored_external_id in song.external_ids:
            external_id = SongExternalId(
                provider=stored_external_id.provider,
                key_type=stored_external_id.key_type,
                external_id=stored_external_id.external_id,
                source=stored_external_id.source,
            )
            external_ids.append(external_id)
        return cls(
            title=song.title,
            artists=artists,
            album=album,
            release_date=stored.release_date,
            isrc=stored.isrc,
            variant=song.variant,
            duration=song.duration,
            external_ids=external_ids,
            md5=song.md5,
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "SongHint":
        external_ids = []
        for stored in payload["external_ids"]:
            external_id = SongExternalId(
                provider=stored["provider"],
                key_type=stored["key_type"],
                external_id=stored["external_id"],
                source=stored["source"],
            )
            external_ids.append(external_id)
        return cls(
            title=payload["title"],
            artists=list(payload["artists"]),
            album=payload["album"],
            release_date=payload["release_date"],
            isrc=payload["isrc"],
            variant=payload["variant"],
            duration=payload["duration"],
            external_ids=external_ids,
            md5=payload["md5"],
        )

    def to_info_hint(self) -> dict[str, Any]:
        info_hint: dict[str, Any] = {}
        if self.title:
            info_hint["title"] = self.title
        if self.artists:
            info_hint["artists"] = list(self.artists)
        if self.album:
            info_hint["album"] = self.album
        if self.release_date:
            info_hint["release_date"] = self.release_date
        if self.isrc:
            info_hint["isrc"] = self.isrc
        return info_hint

    def to_payload(self) -> dict[str, Any]:
        # Every field, for the JSON of a work
        external_ids = []
        for external_id in self.external_ids:
            item = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
                "source": external_id.source,
            }
            external_ids.append(item)
        return {
            "title": self.title,
            "artists": list(self.artists),
            "album": self.album,
            "release_date": self.release_date,
            "isrc": self.isrc,
            "variant": self.variant,
            "duration": self.duration,
            "external_ids": external_ids,
            "md5": self.md5,
        }

    def with_found_file(self, found: "SongHint") -> "SongHint":
        # The wanted song as the user confirmed one of its found songs is it: named as the wanted one, with the length of the
        # found one, whose file it gets, and the external ids of both, the found ones first so its source finds it
        external_ids = list(found.external_ids)
        for external_id in self.external_ids:
            if not found.has_common_external_id(SongHint(external_ids=[external_id])):
                external_ids.append(external_id)
        return SongHint(
            title=self.title,
            artists=list(self.artists),
            album=self.album,
            release_date=self.release_date,
            isrc=self.isrc,
            variant=self.variant,
            duration=found.duration,
            external_ids=external_ids,
        )

    def is_same_song(self, other: "SongHint") -> bool:
        # One external id in common, or the duration known on both sides and the same, the same title and variant and one
        # artist in common; in doubt, not the same
        if self.has_common_external_id(other):
            return True
        if self.duration is None or other.duration is None:
            return False
        if abs(self.duration - other.duration) > DURATION_TOLERANCE_SECONDS:
            return False
        if self.variant != other.variant:
            return False
        if self.title is None or other.title is None:
            return False
        if fold_for_search(self.title) != fold_for_search(other.title):
            return False
        own_artists = []
        for artist in self.artists:
            own_artists.append(fold_for_search(artist))
        for artist in other.artists:
            if fold_for_search(artist) in own_artists:
                return True
        return False

    def has_common_external_id(self, other: "SongHint") -> bool:
        own_triples = set()
        for external_id in self.external_ids:
            own_triples.add((external_id.provider, external_id.key_type, external_id.external_id))
        for external_id in other.external_ids:
            if (external_id.provider, external_id.key_type, external_id.external_id) in own_triples:
                return True
        return False
