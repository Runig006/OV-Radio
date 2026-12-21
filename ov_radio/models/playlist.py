from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from ov_radio.models.base import Entity
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.playlist_user import PlaylistUser
from ov_radio.models.searchable_name import SearchableName


class Playlist(SearchableName, Entity):
    __tablename__ = "playlists"

    # Name with its searchable variant filled by SearchableName, and visibility: a public one is read by everybody, the
    # others only by the users it is shared with
    name: Mapped[str] = mapped_column(String(255))
    name_searchable: Mapped[str] = mapped_column(String(255), index=True)
    public: Mapped[bool] = mapped_column(default=False)

    # Sources, each {id, type, ref, options, sync_deletes, sync_interval_hours, synced_at, attempted_at, last_error};
    # the type picks the downloader, sync_interval_hours None means manual: synced only when asked
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)

    # Expiry, UTC; None keeps it forever
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Songs it has, deleted ones out; only filled by the queries of its repository
    song_count: Mapped[int | None] = query_expression()

    # Relationships
    playlist_songs: Mapped[list[PlaylistSong]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=PlaylistSong.sort,
    )
    playlist_users: Mapped[list[PlaylistUser]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=PlaylistUser.id,
    )
