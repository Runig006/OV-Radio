from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity
from ov_radio.models.external_id import ExternalIdColumns


class AlbumExternalId(ExternalIdColumns, Entity):
    __tablename__ = "album_external_ids"
    __table_args__ = (UniqueConstraint("album_id", "provider", "external_id"),)

    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"))
