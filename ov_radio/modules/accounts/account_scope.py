from enum import StrEnum


class AccountScope(StrEnum):
    # Who an account belongs to: the server, shared by everybody, or one user
    SERVER = "server"
    USER = "user"
