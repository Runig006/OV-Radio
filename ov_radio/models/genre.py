from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from ov_radio.database.base import Entity
from ov_radio.models.genre_external_id import GenreExternalId
from ov_radio.database.searchable_aliases import SearchableAliases
from ov_radio.database.searchable_name import SearchableName


class Genre(SearchableName, SearchableAliases, Entity):
    __tablename__ = "genres"

    # Name and searchable variant, filled by SearchableName
    name: Mapped[str] = mapped_column(String(100), unique=True)
    name_searchable: Mapped[str] = mapped_column(String(100), index=True)

    # Other spellings that mean this genre, e.g. Rock has ["Roca", "rock"], and their searchable variant, filled by
    # SearchableAliases
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    aliases_searchable: Mapped[str] = mapped_column(Text, default="")

    # Songs it has, deleted ones out; only filled by the queries of its repository
    song_count: Mapped[int | None] = query_expression()

    # Relationships
    external_ids: Mapped[list[GenreExternalId]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=GenreExternalId.id,
    )
