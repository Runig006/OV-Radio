from .musicbrainz_error import MusicbrainzError


class MusicbrainzDownError(MusicbrainzError):
    # MusicBrainz does not answer at all: asking for the next song is pointless
    pass
