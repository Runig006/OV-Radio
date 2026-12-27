from enum import StrEnum


class PlaybackType(StrEnum):
    # What a radio is playing, as the followers read it. A live station will be another type: a sound with no end
    SONG = "song"
