from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class Device(Entity):
    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("module", "device_key"),)

    # The module that found the speaker, and the id the speaker itself gives, never its IP
    module: Mapped[str] = mapped_column(String(64))
    device_key: Mapped[str] = mapped_column(String(255))

    name: Mapped[str] = mapped_column(String(255))

    # The radio it sounds, one at most; null when it sounds none
    radio_id: Mapped[int | None] = mapped_column(ForeignKey("radios.id", ondelete="SET NULL"), index=True, nullable=True)

    # Volume from 0 to 100; null while it is not known, and the speaker keeps its own
    volume: Mapped[int | None] = mapped_column(nullable=True)

    # Milliseconds the speaker holds the sound back so that the speakers of a radio sound together; null while it is not
    # set, and the speaker keeps its own
    output_delay_ms: Mapped[int | None] = mapped_column(nullable=True)
