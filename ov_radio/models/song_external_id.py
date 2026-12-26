from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity
from ov_radio.database.external_id import ExternalIdColumns


class SongExternalId(ExternalIdColumns, Entity):
    __tablename__ = "song_external_ids"
    # YouTube videos and Spotify tracks map one-to-one to songs
    __table_args__ = (
        UniqueConstraint("provider", "key_type", "external_id"),
    )

    # Relationship
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"), index=True)
