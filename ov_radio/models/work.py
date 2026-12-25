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
    # payload: type and ref of the source; radio_id for a source of a radio, which loads its songs into the queue; target,
    # as in SUGGEST, for the download of an autodiscover; hint ({title, artists, album, release_date, isrc, variant,
    # duration, external_ids, md5}) for a source a finder found, what the core believes its song is
    DOWNLOAD = 2
    # payload: song_ids and modules, the names of the meta modules to run; empty modules means every enabled one
    META = 3
    # payload: song_ids, the songs still to download; the modules are asked in their order
    SONG_DOWNLOAD = 4
    # payload: radio_id, target (how many discovered songs the queue of the radio has when it is done), module (the one that
    # suggests) and account_user_id (whose accounts the module uses, none when null); it asks the module for songs the radio
    # would like and queues a FIND_SONG work for each one the queue does not have
    SUGGEST = 5
    # payload: radio_id, target and wanted, the hint of the song to find (as the hint of DOWNLOAD); it ends with the song of
    # the library at the end of the queue of the radio, with a DOWNLOAD work of the source found for it, or with nothing
    # when no module finds it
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

    def is_discover_work(self) -> bool:
        # A work of the discover of a radio. A download is one when it has the target of a discover
        if self.type in (WorkType.SUGGEST, WorkType.FIND_SONG):
            return True
        return self.type == WorkType.DOWNLOAD and "target" in self.payload

    def is_parked(self) -> bool:
        # Waiting for its module, with no time to run
        return self.run_at >= PARKED_RUN_AT

    def is_discovering_work(self) -> bool:
        # A work of the discover of a radio that waits or runs: while one of them does, the radio is discovering. A parked
        # one does not, it may wait for its module for ever: the radio may discover again meanwhile, and the song of a
        # parked download is not on its way
        return self.is_discover_work() and not self.is_parked()
