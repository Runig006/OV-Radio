import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from ov_radio.modules.errors.invalid_ref_error import InvalidRefError

# The pages yt-dlp is given
VIDEO_URL = "https://www.youtube.com/watch?v="
PLAYLIST_URL = "https://www.youtube.com/playlist?list="

# A video id is always 11 characters; a playlist id is longer. Its prefix (PL, OLAK5uy_, RD, LR...) is not checked:
# YouTube adds new ones, and the length alone tells it from a video id
VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{12,}$")

# Hosts of the URLs it accepts
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com")
SHORT_HOSTS = ("youtu.be", "www.youtu.be")


class YoutubeReference:
    # The ref of a source is {"url": <what the user pasted>}, {"video_id": ...} or {"playlist_id": ...}; it becomes the
    # URL of a video or a playlist. A video URL that comes with a list is the video; /watch with only a list is the list

    def build_url(self, ref: dict[str, Any]) -> str:
        if "video_id" in ref:
            return VIDEO_URL + ref["video_id"]
        if "playlist_id" in ref:
            return PLAYLIST_URL + ref["playlist_id"]
        text = ref.get("url")
        if not isinstance(text, str):
            raise InvalidRefError("The link of a YouTube source is missing")
        url = self.parse_text(text)
        if url is None:
            raise InvalidRefError(f"Not a YouTube video or playlist: {text}")
        return url

    def parse_text(self, text: str) -> str | None:
        # A bare playlist id or video id, else a URL
        stripped_text = text.strip()
        if PLAYLIST_ID_PATTERN.match(stripped_text):
            return PLAYLIST_URL + stripped_text
        if VIDEO_ID_PATTERN.match(stripped_text):
            return VIDEO_URL + stripped_text
        return self.parse_url(stripped_text)

    def parse_url(self, text: str) -> str | None:
        # A URL without scheme (youtube.com/...) is read as https
        if "://" not in text:
            text = "https://" + text
        parsed = urlparse(text)
        host = (parsed.hostname or "").lower()
        query = parse_qs(parsed.query)
        segments = []
        for segment in parsed.path.split("/"):
            if segment:
                segments.append(segment)

        # youtu.be/<video id>
        if host in SHORT_HOSTS:
            if len(segments) == 1 and VIDEO_ID_PATTERN.match(segments[0]):
                return VIDEO_URL + segments[0]
            return None
        if host not in YOUTUBE_HOSTS:
            return None

        # /watch?v=<video id>, /shorts/<video id>, and /playlist or /watch with only list=<playlist id>
        if segments == ["watch"] and VIDEO_ID_PATTERN.match(query.get("v", [""])[0]):
            return VIDEO_URL + query["v"][0]
        if len(segments) == 2 and segments[0] == "shorts" and VIDEO_ID_PATTERN.match(segments[1]):
            return VIDEO_URL + segments[1]
        if segments in (["playlist"], ["watch"]) and PLAYLIST_ID_PATTERN.match(query.get("list", [""])[0]):
            return PLAYLIST_URL + query["list"][0]
        return None
