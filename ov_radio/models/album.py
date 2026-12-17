from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship, validates

from ov_radio.casts.catalog_path import CatalogPath, validate_ref
from ov_radio.config import get_settings
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.models.artist import Artist
from ov_radio.models.base import Entity
from ov_radio.models.searchable_name import SearchableName


class Album(SearchableName, Entity):
    __tablename__ = "albums"

    # Name and searchable variant, filled by SearchableName
    name: Mapped[str] = mapped_column(String(255))
    name_searchable: Mapped[str] = mapped_column(String(255), index=True)
    year: Mapped[int | None]

    # Cover image, a storage ref '<storage>://<key>'
    cover: Mapped[str | None] = mapped_column(CatalogPath())

    # Songs it has, deleted ones out; only filled by the queries of its repository
    song_count: Mapped[int | None] = query_expression()

    # Relationships
    album_artists: Mapped[list[AlbumArtist]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=AlbumArtist.sort,
    )
    external_ids: Mapped[list[AlbumExternalId]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=AlbumExternalId.id,
    )

    @validates("cover")
    def check_cover_ref(self, key: str, value: str | None) -> str | None:
        # Cover holds a full ref of a known storage
        if value is None:
            return None
        return validate_ref(value, get_settings().storage_names())

    # The album_artists must be loaded; no artists is various artists
    def get_first_artist(self) -> Artist | None:
        if len(self.album_artists) == 0:
            return None
        return self.album_artists[0].artist
