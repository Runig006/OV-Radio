class DeezerError(Exception):
    # Deezer answers its errors with status 200 and an 'error' object: the text is its message, code its number (4 is the
    # quota of calls)

    def __init__(self, message: str, code: int | None) -> None:
        super().__init__(message)
        self.code = code
