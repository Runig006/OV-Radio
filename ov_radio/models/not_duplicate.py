from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class NotDuplicate(Entity):
    __tablename__ = "not_duplicates"
    # Two rows of one kind the user said are not the same, the lower id first: the duplicate finder leaves the pair out
    __table_args__ = (
        UniqueConstraint("kind", "first_id", "second_id"),
    )

    # The table of the rows: songs, artists, albums or genres
    kind: Mapped[str] = mapped_column(String(20))
    first_id: Mapped[int]
    second_id: Mapped[int] = mapped_column(index=True)
