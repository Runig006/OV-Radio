from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, query_expression

from ov_radio.database.base import Entity


# A user a playlist is shared with. An editor changes it, shares it and deletes it, the others only read it; a playlist
# always keeps one editor at least
class PlaylistUser(Entity):
    __tablename__ = "playlist_users"
    __table_args__ = (UniqueConstraint("playlist_id", "user_id"),)

    playlist_id: Mapped[int] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    can_edit: Mapped[bool] = mapped_column(default=False)

    # Name of the user, for whoever cannot read the users; only filled by the queries of the playlist repository
    user_name: Mapped[str | None] = query_expression()
