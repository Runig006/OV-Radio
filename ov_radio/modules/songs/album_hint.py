from dataclasses import dataclass, field
from typing import Any

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.album import Album
from ov_radio.models.album_external_id import AlbumExternalId


@dataclass
class AlbumHint:
    # An album in memory, never saved: what a module believes an album is, or an album of the library as the modules get
    # it. It goes between the modules, the core and the front; year is the one of its first release
    title: str
    artists: list[str] = field(default_factory=list)
    year: int | None = None
    external_ids: list[AlbumExternalId] = field(default_factory=list)

    @classmethod
    def from_album(cls, album: Album) -> "AlbumHint":
        # An album of the library, with its album_artists and external ids loaded
        artists = []
        for album_artist in album.album_artists:
            artists.append(album_artist.artist.name)
        external_ids = []
        for stored in album.external_ids:
            external_id = AlbumExternalId(
                provider=stored.provider,
                key_type=stored.key_type,
                external_id=stored.external_id,
                source=stored.source,
            )
            external_ids.append(external_id)
        return cls(
            title=album.name,
            artists=artists,
            year=album.year,
            external_ids=external_ids,
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "AlbumHint":
        external_ids = []
        for stored in payload["external_ids"]:
            external_id = AlbumExternalId(
                provider=stored["provider"],
                key_type=stored["key_type"],
                external_id=stored["external_id"],
                source=stored["source"],
            )
            external_ids.append(external_id)
        return cls(
            title=payload["title"],
            artists=list(payload["artists"]),
            year=payload["year"],
            external_ids=external_ids,
        )

    def to_payload(self) -> dict[str, Any]:
        # Every field, for the front, which sends it back as it came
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
            "year": self.year,
            "external_ids": external_ids,
        }

    def find_external_id(self, provider: str, key_type: str) -> str | None:
        for external_id in self.external_ids:
            if external_id.provider == provider and external_id.key_type == key_type:
                return external_id.external_id
        return None

    def is_album(self, album: Album) -> bool:
        # An album of the library, with its external ids loaded, is this one when they have one external id in common, or
        # the same name or one of its aliases
        own_triples = set()
        for external_id in self.external_ids:
            own_triples.add((external_id.provider, external_id.key_type, external_id.external_id))
        for external_id in album.external_ids:
            if (external_id.provider, external_id.key_type, external_id.external_id) in own_triples:
                return True
        title = fold_for_search(self.title)
        if title == album.name_searchable:
            return True
        for alias in album.aliases:
            if fold_for_search(alias) == title:
                return True
        return False
