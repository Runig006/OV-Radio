from enum import StrEnum


class CallPurpose(StrEnum):
    # What a call to a module is for, which decides the account it gets: DOWNLOAD the one of the user of the work, else
    # the server's; PERSONAL (suggest and find) only the user's own; META none
    DOWNLOAD = "download"
    PERSONAL = "personal"
    META = "meta"
