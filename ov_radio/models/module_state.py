from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class ModuleState(Entity):
    __tablename__ = "module_states"

    # The switch of an installed module, kept by the core: a module without a row is on
    name: Mapped[str] = mapped_column(String(100), unique=True)
    is_enabled: Mapped[bool] = mapped_column(default=True)
