from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ov_radio.database.base import Entity
from ov_radio.models.artist import Artist


# An artist of an album; an album without any is various artists
class AlbumArtist(Entity):
    __tablename__ = "album_artists"
    __table_args__ = (
        UniqueConstraint("album_id", "artist_id"),
    )

    # Album and artist; the albums of an artist are looked up by artist_id, the unique key starts with album_id
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"))
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="RESTRICT"), index=True)

    # Credit order, 0 first; the first one gives the folder of the album
    sort: Mapped[int]

    # Relationships
    artist: Mapped[Artist] = relationship(lazy="raise", viewonly=True)
