from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ov_radio.database.base import Entity
from ov_radio.models.artist import Artist


class ArtistSong(Entity):
    __tablename__ = "artist_songs"
    __table_args__ = (
        UniqueConstraint("song_id", "artist_id"),
        # Primary artist of a song
        Index(None, "song_id", "is_primary"),
    )

    # Song and artist; the songs of an artist are looked up by artist_id, the unique key starts with song_id
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"))
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="RESTRICT"), index=True)

    # Credit order, 0 first
    sort: Mapped[int]

    # Primary artist flag; one per song, picks the catalog folder of songs without album
    is_primary: Mapped[bool] = mapped_column(default=False)

    # Relationships
    artist: Mapped[Artist] = relationship(lazy="raise", viewonly=True)
