from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class PlaylistSong(Entity):
    __tablename__ = "playlist_songs"
    __table_args__ = (Index(None, "playlist_id", "sort"),)

    # Playlist and song; a song can be twice in the same playlist
    playlist_id: Mapped[int] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"), index=True)

    # Order in the playlist
    sort: Mapped[int]

    # Source that added it; None when added by hand, and then a sync never removes it
    source_id: Mapped[str | None] = mapped_column(String(36))
