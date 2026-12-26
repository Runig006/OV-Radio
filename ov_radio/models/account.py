from datetime import datetime
from enum import IntEnum

from sqlalchemy import DateTime, ForeignKey, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class AccountStatus(IntEnum):
    CONNECTED = 1
    # Its session is dead and renewing it cannot bring it back: the user has to connect it again
    EXPIRED = 2


class Account(Entity):
    __tablename__ = "external_accounts"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    # The owner; null is the account of the server
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)

    # The NAME of the type of account, declared by a module
    name: Mapped[str] = mapped_column(String(64))

    # The values of the account as JSON, encrypted (see SecretCipher). They never leave the server: neither the API nor a log
    # nor an error text holds them. MEDIUMTEXT on MySQL and MariaDB, where Text holds only 64 KB
    values_encrypted: Mapped[str] = mapped_column(Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb"))

    status: Mapped[int] = mapped_column(SmallInteger, default=AccountStatus.CONNECTED)

    # Why the last renew failed, or why the account expired
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # When the next renew is due; null never
    renew_at: Mapped[datetime | None] = mapped_column(DateTime, index=True, nullable=True)
