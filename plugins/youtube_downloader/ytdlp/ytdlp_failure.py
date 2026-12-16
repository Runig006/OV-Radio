from ov_radio.modules.base.authentication_error import AuthenticationError
from ov_radio.modules.base.binary_result import BinaryResult
from ov_radio.modules.base.not_found_error import NotFoundError
from ov_radio.modules.base.temporary_error import TemporaryError

# Pieces of yt-dlp errors that mean YouTube wants a sign-in: cookies or a PO token provider are needed
AUTHENTICATION_MARKERS = ("Sign in to confirm", "not a bot", "cookies")

# Pieces of yt-dlp errors that mean the video or the playlist is gone, not that the call failed
UNAVAILABLE_MARKERS = ("Video unavailable", "not available", "does not exist")

STDERR_TAIL_CHARS = 500


def raise_for_failure(result: BinaryResult) -> None:
    # A sign-in request changes nothing by trying again, an unavailable video is not found, anything else is worth trying again
    if result.returncode == 0:
        return
    tail = result.stderr.strip()[-STDERR_TAIL_CHARS:]
    for marker in AUTHENTICATION_MARKERS:
        if marker in tail:
            raise AuthenticationError(f"YouTube asks for a sign-in: the cookies or a PO token provider (settings cookies and pot_provider) are needed. yt-dlp said: {tail}")
    for marker in UNAVAILABLE_MARKERS:
        if marker in tail:
            raise NotFoundError(tail)
    raise TemporaryError(f"yt-dlp exited with {result.returncode}: {tail}")
