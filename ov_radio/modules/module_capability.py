from enum import StrEnum


class ModuleCapability(StrEnum):
    # The module takes sources of its types and downloads their songs
    DOWNLOAD = "download"
    # The module builds a source that downloads again one song from its external id
    SONG_SOURCE = "song_source"
    # The module looks at the songs after they are downloaded and writes their metadata
    META = "meta"
    # The module searches songs by hand and writes the candidate the user picks
    FIND = "find"
