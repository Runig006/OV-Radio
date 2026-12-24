from ov_radio.modules.errors.permanent_error import PermanentError

from ..binaries.process_result import ProcessResult
from .ytdlp_output_log import ERROR_PREFIX
from .ytdlp_sign_in_error import YtdlpSignInError

# What yt-dlp says when YouTube takes it for a bot: every video gets the same answer until a YouTube account is connected
# or a PO token provider is set
BOT_MARKERS = ("not a bot",)

# What yt-dlp says of a video that is gone for good: removed, private, or of a closed account. Asking again gets the same
GONE_MARKERS = ("Video unavailable", "Private video", "has been removed", "no longer available", "has been terminated")

STDERR_TAIL_CHARS = 500


class YtdlpFailure:
    # Turns a yt-dlp that exited with an error into an exception with what it said: its ERROR lines, or the end of its
    # stderr when it printed none, so the warnings before them do not push them out

    def raise_for_result(self, result: ProcessResult) -> None:
        if result.returncode == 0:
            return
        said = self.find_errors(result.stderr)[:STDERR_TAIL_CHARS]
        for marker in BOT_MARKERS:
            if marker in said:
                raise YtdlpSignInError(f"YouTube asks for a sign-in: connect a YouTube account or set a PO token provider. yt-dlp said: {said}")
        for marker in GONE_MARKERS:
            if marker in said:
                raise PermanentError(f"yt-dlp exited with {result.returncode}: {said}")
        raise RuntimeError(f"yt-dlp exited with {result.returncode}: {said}")

    def find_errors(self, stderr: str) -> str:
        errors = []
        for line in stderr.splitlines():
            text = line.strip()
            if text.startswith(ERROR_PREFIX):
                errors.append(text)
        if not errors:
            return stderr.strip()[-STDERR_TAIL_CHARS:]
        return "\n".join(errors)
