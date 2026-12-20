class SongClue:
    # A guess of what the song is: a title, the artists and the album to look for it with

    def __init__(self, title: str, artists: list[str], album: str | None = None) -> None:
        self.title = title
        self.artists = artists
        self.album = album
