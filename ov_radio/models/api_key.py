from sqlalchemy import CHAR, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity


class ApiKey(Entity):
    __tablename__ = "api_keys"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    # Client name, e.g. "Symfonium", "Music Assistant"
    name: Mapped[str] = mapped_column(String(255))

    # sha256 hash, not argon2; looked up by its hash
    key_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
