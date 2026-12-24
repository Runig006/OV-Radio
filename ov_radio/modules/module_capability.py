from enum import StrEnum


class ModuleCapability(StrEnum):
    # The module takes sources of its types and downloads their songs
    DOWNLOAD = "download"
    # The module downloads the songs the database has that carry an external id of its own
    SONG_DOWNLOAD = "song_download"
    # The module looks at the songs after they are downloaded and writes their metadata
    META = "meta"
    # The module searches songs by hand and writes the candidate the user picks
    FIND_META = "find_meta"
    # The module finds a song the app wants: one the database has, or a new one it saves for a download module
    FIND_SONG = "find_song"
    # The module says which songs it would like to hear after one: they are wanted, never saved
    SUGGEST = "suggest"
