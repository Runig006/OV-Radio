from typing import Any

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship, validates

from ov_radio.casts.catalog_path import CatalogPath, validate_ref
from ov_radio.config import get_settings
from ov_radio.database.base import Entity
from ov_radio.database.searchable_name import SearchableName
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.playlist_user import PlaylistUser


class Playlist(SearchableName, Entity):
    __tablename__ = "playlists"

    # Name with its searchable variant filled by SearchableName, and visibility: a public one is read by everybody, the
    # others only by the users it is shared with
    name: Mapped[str] = mapped_column(String(255))
    name_searchable: Mapped[str] = mapped_column(String(255), index=True)
    public: Mapped[bool] = mapped_column(default=False)

    # Cover image, a storage ref '<storage>://<key>'
    cover: Mapped[str | None] = mapped_column(CatalogPath())

    # Sources, each {id, type, module, ref, options, sync_deletes, sync_interval_hours, synced_at, attempted_at,
    # last_error}; the type says which downloaders are asked, the module only whose form drew the ref, and
    # sync_interval_hours None means manual: synced only when asked
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)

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

    @validates("cover")
    def check_cover_ref(self, key: str, value: str | None) -> str | None:
        # Cover holds a full ref of a known storage
        if value is None:
            return None
        return validate_ref(value, get_settings().storage_names())
