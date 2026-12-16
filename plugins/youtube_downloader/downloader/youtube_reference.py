import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from ov_radio.modules.base.permanent_error import PermanentError

VIDEO_URL = "https://www.youtube.com/watch?v="
PLAYLIST_URL = "https://www.youtube.com/playlist?list="

# Refs of this module: {"video_id": "..."} or {"playlist_id": "..."}
VIDEO_ID_KEY = "video_id"
PLAYLIST_ID_KEY = "playlist_id"

# What a user may paste: a video id is always 11 characters; a playlist id starts with one of the known prefixes and is longer
VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_PATTERN = re.compile(r"^(PL|OLAK5uy_|RDCLAK|RD|UU|FL|LL)[A-Za-z0-9_-]{10,}$")

# Hosts of the URLs that parse accepts
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com")
SHORT_HOSTS = ("youtu.be", "www.youtu.be")


def build_url(ref: dict[str, Any]) -> str:
    # The URL yt-dlp is given, from a video ref or a playlist ref
    if ref.get(VIDEO_ID_KEY):
        return f"{VIDEO_URL}{ref[VIDEO_ID_KEY]}"
    if ref.get(PLAYLIST_ID_KEY):
        return f"{PLAYLIST_URL}{ref[PLAYLIST_ID_KEY]}"
    raise PermanentError(f"Invalid youtube ref, it needs {VIDEO_ID_KEY} or {PLAYLIST_ID_KEY}: {ref}")


def parse_url(text: str) -> dict[str, Any] | None:
    # A URL without scheme (youtube.com/...) is read as https
    if "://" not in text:
        text = f"https://{text}"
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    segments: list[str] = []
    for segment in parsed.path.split("/"):
        if segment:
            segments.append(segment)
    query = parse_qs(parsed.query)

    # youtu.be/<video id>
    if host in SHORT_HOSTS:
        if len(segments) == 1 and VIDEO_ID_PATTERN.match(segments[0]):
            return {VIDEO_ID_KEY: segments[0]}
        return None
    if host not in YOUTUBE_HOSTS:
        return None

    # /watch?v=<video id>, the video wins over a list that comes with it
    if segments == ["watch"]:
        video_id = query.get("v", [""])[0]
        if VIDEO_ID_PATTERN.match(video_id):
            return {VIDEO_ID_KEY: video_id}
        return None

    # /shorts/<video id>
    if len(segments) == 2 and segments[0] == "shorts":
        if VIDEO_ID_PATTERN.match(segments[1]):
            return {VIDEO_ID_KEY: segments[1]}
        return None

    # /playlist?list=<playlist id>
    if segments == ["playlist"]:
        playlist_id = query.get("list", [""])[0]
        if PLAYLIST_ID_PATTERN.match(playlist_id):
            return {PLAYLIST_ID_KEY: playlist_id}
    return None


def parse_reference(text: str) -> dict[str, Any] | None:
    # A bare playlist id or video id, else a URL
    text = text.strip()
    if PLAYLIST_ID_PATTERN.match(text):
        return {PLAYLIST_ID_KEY: text}
    if VIDEO_ID_PATTERN.match(text):
        return {VIDEO_ID_KEY: text}
    return parse_url(text)
