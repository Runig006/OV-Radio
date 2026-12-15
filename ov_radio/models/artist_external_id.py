from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity
from ov_radio.models.external_id import ExternalIdColumns


class ArtistExternalId(ExternalIdColumns, Entity):
    __tablename__ = "artist_external_ids"
    __table_args__ = (UniqueConstraint("artist_id", "provider", "external_id"),)

    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
