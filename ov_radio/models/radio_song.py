from enum import IntEnum

from sqlalchemy import ForeignKey, Index, SmallInteger, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class RadioSongOrigin(IntEnum):
    # Added by the user
    HAND = 1
    # Brought by a source loaded into the radio
    SOURCE = 2
    # Brought by the autodiscover
    DISCOVERED = 3


# The origins whose songs the autodiscover starts from
SEED_ORIGINS = (RadioSongOrigin.HAND, RadioSongOrigin.SOURCE)


class RadioSong(Entity):
    __tablename__ = "radio_songs"
    __table_args__ = (
        UniqueConstraint("radio_id", "song_id"),
        Index(None, "radio_id", "sort"),
        # One marker at most per radio; SQLite keeps it, MySQL has no partial indexes
        Index("radio_songs_playing_unique", "radio_id", unique=True, sqlite_where=text("playing = 1")),
    )

    # Radio and song; a song is once in a queue
    radio_id: Mapped[int] = mapped_column(ForeignKey("radios.id", ondelete="CASCADE"))
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"), index=True)

    # Order in the queue
    sort: Mapped[int]

    # Who put it in the queue
    origin: Mapped[int] = mapped_column(SmallInteger)

    # The entry the radio is on, also while paused; only written when the song changes. No entry marked: the first one
    playing: Mapped[bool] = mapped_column(default=False)
