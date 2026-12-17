# Codes of the Subsonic API, as the clients read them in the error of a failed answer
ERROR_GENERIC = 0
ERROR_MISSING_PARAMETER = 10
ERROR_WRONG_CREDENTIALS = 40
ERROR_API_KEY_AND_USER = 43
ERROR_INVALID_API_KEY = 44
ERROR_NOT_AUTHORIZED = 50
ERROR_NOT_FOUND = 70


class SubsonicError(Exception):
    # An error of the answer: the envelope comes with status failed, this code and this message
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
