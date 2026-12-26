from sqlalchemy import CHAR, JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class ApiKey(Entity):
    __tablename__ = "api_keys"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    # Client name, e.g. "Symfonium", "Music Assistant"
    name: Mapped[str] = mapped_column(String(255))

    # HMAC-SHA256 of the key (see SecretCipher): a key sent whole is found by it
    key_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)

    # The key encrypted, for the clients that never send it whole (the Subsonic token is md5(key + salt)); null in the
    # keys made before it, which open nothing
    key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Names of the modules this key opens, e.g. ["subsonic", "mcp"]; a module never sees a key it is not in
    modules: Mapped[list[str]] = mapped_column(JSON, default=list)
