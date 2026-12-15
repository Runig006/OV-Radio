from enum import StrEnum

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.models.base import Entity


class Permission(StrEnum):
    LIBRARY_VIEW = "library.view"
    LIBRARY_MANAGE = "library.manage"
    DOWNLOADS_MANAGE = "downloads.manage"
    PLAYLISTS_MANAGE = "playlists.manage"
    USERS_MANAGE = "users.manage"


class User(Entity):
    __tablename__ = "users"

    # Name and password, an argon2 hash only for the front; Subsonic clients use api_keys
    name: Mapped[str] = mapped_column(String(255), unique=True)
    password: Mapped[str] = mapped_column(String(255))

    # Permissions, as permission.value strings
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list)

    def can(self, permission: Permission) -> bool:
        return permission.value in self.permissions
