from enum import StrEnum

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ov_radio.database.base import Entity


class Permission(StrEnum):
    # See the library and play it, with the playlists shared with the user and the public ones
    LIBRARY_VIEW = "library.view"
    # Change, cut, download again and delete what the library has
    LIBRARY_EDIT = "library.edit"
    # Bring new songs: downloads, uploads and the sources of the playlists the user edits
    LIBRARY_ADD = "library.add"
    # Make new playlists; what a user may edit in one is decided by who it is shared with
    PLAYLISTS_CREATE = "playlists.create"
    # The users with their permissions and their API keys, the workers and the logs
    USERS_MANAGE = "users.manage"
    # The settings of the system and of the modules: their values, the switches of the modules, the accounts of the
    # server and the speakers, with the passes over the whole library that the settings page starts
    SETTINGS_MANAGE = "settings.manage"


class User(Entity):
    __tablename__ = "users"

    # Name and password, an argon2 hash only for the front; Subsonic clients use api_keys
    name: Mapped[str] = mapped_column(String(255), unique=True)
    password: Mapped[str] = mapped_column(String(255))

    # Permissions, as permission.value strings
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list)

    def can(self, permission: Permission) -> bool:
        return permission.value in self.permissions
