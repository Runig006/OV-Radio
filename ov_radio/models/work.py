from datetime import datetime
from enum import IntEnum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity


# The run_at of a work whose module is switched off: it waits there, without spending attempts, until the module is
# switched on
PARKED_RUN_AT = datetime(9999, 1, 1)


class WorkType(IntEnum):
    SYNC_SOURCE = 1
    DOWNLOAD = 2
    # payload: song_ids and modules, the names of the meta modules to run; empty modules means every enabled one
    META = 3
    # payload: song_ids, the songs still to download; the modules are asked in their order
    SONG_DOWNLOAD = 4
    # payload: radio_id, target (how many discovered songs the queue of the radio has when it is done) and account_user_id (whose
    # accounts the modules use, none when null); it asks the modules for songs the radio would like and queues a FIND_SONG
    # work for each one
    SUGGEST = 5
    # payload: radio_id, target and wanted, the song to find ({title, variant, duration, info_hint, external_ids}); it ends
    # with the song at the end of the queue of the radio, or without it when no module finds it
    FIND_SONG = 6


class Work(Entity):
    __tablename__ = "works"

    type: Mapped[int] = mapped_column(SmallInteger)
    playlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("playlists.id", ondelete="CASCADE"),
        index=True,
    )
    radio_id: Mapped[int | None] = mapped_column(
        ForeignKey("radios.id", ondelete="CASCADE"),
        index=True,
    )
    # Who asked for the work; the accounts it uses are theirs. Null when nobody did, or the user is gone
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
    )
    source_id: Mapped[str | None] = mapped_column(String(36))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(default=0)
    run_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)
