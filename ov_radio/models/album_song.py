from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ov_radio.database.base import Entity
from ov_radio.models.album import Album


# A song on an album: the same recording can be on the original album and on compilations
class AlbumSong(Entity):
    __tablename__ = "album_songs"
    __table_args__ = (
        UniqueConstraint("song_id", "album_id"),
        # Album tracklist in order / primary album of a song
        Index(None, "album_id", "disc", "track"),
        Index(None, "song_id", "is_primary"),
    )

    # Identifiers and position
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"))
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="RESTRICT"))
    disc: Mapped[int | None]
    track: Mapped[int | None]

    # Primary album flag; one per song, shown by Subsonic as albumId
    is_primary: Mapped[bool] = mapped_column(default=False)

    # Relationships
    album: Mapped[Album] = relationship(lazy="raise", viewonly=True)
