from typing import Any

# Titles yt-dlp gives to the entries of a playlist it cannot read
UNAVAILABLE_TITLES = ("[Private video]", "[Deleted video]")

# Length of the title column
TITLE_MAX_LENGTH = 255


class YoutubeEntry:
    # One video as yt-dlp prints it with --dump-json. YouTube is not sure of what a video is: the song takes the title,
    # and what the video says of artists, album and year is only a hint

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def get_video_id(self) -> str | None:
        return self.data.get("id")

    def is_available(self) -> bool:
        return self.data.get("title") not in UNAVAILABLE_TITLES

    def build_title(self) -> str:
        # The track of YouTube Music, else the title of the video as it is, else the id
        title = self.data["id"]
        if self.data.get("title"):
            title = self.data["title"]
        if self.data.get("track"):
            title = self.data["track"]
        return title[:TITLE_MAX_LENGTH]

    def build_duration(self) -> int | None:
        if self.data.get("duration") is None:
            return None
        return round(self.data["duration"])

    def build_info_hint(self) -> dict[str, Any]:
        # The artists of YouTube Music, else the channel; only what the video has
        hint = {}
        if self.data.get("title"):
            hint["title"] = self.data["title"]
        artists = self.build_hint_artists()
        if artists:
            hint["artists"] = artists
        if self.data.get("album"):
            hint["album"] = self.data["album"]
        if self.data.get("release_year"):
            hint["release_date"] = str(self.data["release_year"])
        return hint

    def build_hint_artists(self) -> list[str]:
        if self.data.get("artists"):
            return list(self.data["artists"])
        if self.data.get("artist"):
            return [self.data["artist"]]
        if self.data.get("channel"):
            return [self.data["channel"]]
        if self.data.get("uploader"):
            return [self.data["uploader"]]
        return []
