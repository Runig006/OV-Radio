class SongClue:
    # A guess of what the song is: a title and the artists to look for it with

    def __init__(self, title: str, artists: list[str]) -> None:
        self.title = title
        self.artists = artists
