from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ov_radio.database.base import Entity
from ov_radio.models.genre import Genre


class GenreSong(Entity):
    __tablename__ = "genre_songs"
    __table_args__ = (UniqueConstraint("song_id", "genre_id"),)

    # Song and genre; the songs of a genre are looked up by genre_id, the unique key starts with song_id
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"))
    genre_id: Mapped[int] = mapped_column(ForeignKey("genres.id", ondelete="RESTRICT"), index=True)

    # Most relevant genre first, 0 first
    sort: Mapped[int]

    # Relationships
    genre: Mapped[Genre] = relationship(lazy="raise", viewonly=True)
