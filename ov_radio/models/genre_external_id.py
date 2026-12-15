from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity
from ov_radio.models.external_id import ExternalIdColumns


class GenreExternalId(ExternalIdColumns, Entity):
    __tablename__ = "genre_external_ids"
    __table_args__ = (UniqueConstraint("genre_id", "provider", "external_id"),)

    genre_id: Mapped[int] = mapped_column(ForeignKey("genres.id", ondelete="CASCADE"))
