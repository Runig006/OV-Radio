from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong


class Playlist(Entity):
    __tablename__ = "playlists"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    public: Mapped[bool] = mapped_column(default=False)

    # Sync, sources typed by their module; sync_interval_hours counts from synced_at, None syncs only when asked
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    sync_interval_hours: Mapped[int | None] = mapped_column(SmallInteger)

    # Expiry, UTC; None keeps it forever
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Relationships
    playlist_songs: Mapped[list[PlaylistSong]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=PlaylistSong.sort,
    )
