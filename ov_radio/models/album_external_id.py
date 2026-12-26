from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity
from ov_radio.database.external_id import ExternalIdColumns


class AlbumExternalId(ExternalIdColumns, Entity):
    __tablename__ = "album_external_ids"
    __table_args__ = (
        UniqueConstraint("album_id", "provider", "key_type", "external_id"),
        Index("album_external_ids_provider_key_type_external_id_index", "provider", "key_type", "external_id"),
    )

    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"))
