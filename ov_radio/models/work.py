from datetime import datetime
from enum import IntEnum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity


class WorkType(IntEnum):
    SYNC_SOURCE = 1
    DOWNLOAD = 2
    META = 3


class Work(Entity):
    __tablename__ = "works"

    type: Mapped[int] = mapped_column(SmallInteger)
    playlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("playlists.id", ondelete="CASCADE"),
        index=True,
    )
    source_id: Mapped[str | None] = mapped_column(String(36))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(default=0)
    run_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)
