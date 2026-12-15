from typing import Any

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity


class Setting(Entity):
    __tablename__ = "settings"

    # Setting key, e.g. root.group.name
    key: Mapped[str] = mapped_column(String(255), unique=True)

    # Value, any JSON-serializable type
    value: Mapped[Any] = mapped_column(JSON)
