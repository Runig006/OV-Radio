from typing import Any

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class Setting(Entity):
    __tablename__ = "settings"

    # Registered by the code that uses it, key like root.group.name; type and options tell how to show and edit it
    key: Mapped[str] = mapped_column(String(255), unique=True)
    type: Mapped[str] = mapped_column(String(50))
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # Value, any JSON-serializable type; starts as the default given at register
    value: Mapped[Any] = mapped_column(JSON)
