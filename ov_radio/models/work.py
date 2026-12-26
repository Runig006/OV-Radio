from datetime import datetime
from enum import IntEnum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


# The run_at of a work whose module is switched off: it waits there, without spending attempts, until the module is
# switched on
PARKED_RUN_AT = datetime(9999, 1, 1)


class WorkType(IntEnum):
    SYNC_SOURCE = 1
    DOWNLOAD = 2
    META = 3
    SONG_DOWNLOAD = 4
    SUGGEST = 5
    FIND_SONG = 6
    IMPORT = 7
    RADIO_SOURCE = 8
    ADD_DISCOVER = 9


class Work(Entity):
    __tablename__ = "works"
    __table_args__ = (Index(None, "type", "ended_at"),)
    type: Mapped[int] = mapped_column(SmallInteger)
    source_id: Mapped[str | None] = mapped_column(String(36))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # The attempts it spent and the error of the last one; once it ended, the error it failed with, none when it ended
    # well
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    # When it runs next; none while it waits for its children, and once it ended
    run_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)

    # When it ended for good, done or failed with no attempts left, and what it gave back, as the result class of its
    # type writes it; a work that failed may give back what it did before. The open works are the ones without an end
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    # The parent that waits for it and the key the parent reads its result by; none for a work asked for on its own
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("works.id", ondelete="CASCADE"), index=True)
    key: Mapped[str | None] = mapped_column(String(64))

    def is_parked(self) -> bool:
        # Waiting for its module, with no time to run
        return self.run_at is not None and self.run_at >= PARKED_RUN_AT
