from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship, validates

from ov_radio.casts.catalog_path import CatalogPath, validate_ref
from ov_radio.config import get_settings
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.database.base import Entity
from ov_radio.database.searchable_aliases import SearchableAliases
from ov_radio.database.searchable_name import SearchableName


class Artist(SearchableName, SearchableAliases, Entity):
    __tablename__ = "artists"

    # Name and searchable variant, filled by SearchableName
    name: Mapped[str] = mapped_column(String(255))
    name_searchable: Mapped[str] = mapped_column(String(255), index=True)

    # Other names it goes by, e.g. the one of an artist merged into it, and their searchable variant, filled by
    # SearchableAliases
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    aliases_searchable: Mapped[str] = mapped_column(Text, default="")

    # Main picture, a storage ref '<storage>://<key>'
    image: Mapped[str | None] = mapped_column(CatalogPath())

    # Songs it has, deleted ones out; only filled by the queries of its repository
    song_count: Mapped[int | None] = query_expression()

    # Relationships
    external_ids: Mapped[list[ArtistExternalId]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=ArtistExternalId.id,
    )

    @validates("image")
    def check_image_ref(self, key: str, value: str | None) -> str | None:
        # Image holds a full ref of a known storage
        if value is None:
            return None
        return validate_ref(value, get_settings().storage_names())
