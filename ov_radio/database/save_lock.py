from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Base


class SaveLock(Base):
    __tablename__ = "save_locks"

    # One row per table whose saves look for an existing row before writing; a save holds the row of its table, FOR
    # UPDATE, until it commits. SQLite does not use it: BEGIN IMMEDIATE locks the whole database there
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
