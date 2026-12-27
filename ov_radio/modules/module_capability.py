from enum import StrEnum


class ModuleCapability(StrEnum):
    # The module takes sources of its types and downloads their songs
    DOWNLOAD_SOURCE = "download_source"
    # The module downloads the songs of the database that carry an external id of its own
    DOWNLOAD_SONG = "download_song"
    # The module looks at the songs after they are downloaded and writes their metadata
    ADD_META = "add_meta"
    # The module searches one song of the library by hand and writes the candidate the user picks
    IDENTIFY_SONG = "identify_song"
    # The module turns the songs the app wants into sources a download module takes
    FIND_SONG = "find_song"
    # The module says which songs it would like to hear after some songs of the library: they are hints, never saved
    SUGGEST = "suggest"
    # The module knows the albums of an artist and the songs of an album, for the ones the library does not have
    LIST_DISCOGRAPHY = "list_discography"
    # The module answers routes of its own at the root of the app, e.g. /rest or /mcp
    ROUTES = "routes"
    # The module finds speakers by itself and plays on them what the radios they are in sound
    OUTPUT = "output"
