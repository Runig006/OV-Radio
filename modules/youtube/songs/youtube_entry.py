import re
from typing import Any

from ov_radio.modules.songs.song_hint import SongHint

# Titles yt-dlp gives to the entries of a playlist it cannot read
UNAVAILABLE_TITLES = ("[Private video]", "[Deleted video]")

# Length of the title column
TITLE_MAX_LENGTH = 255

# The word an upload uses for a sped or slowed version of a song, in group 1
VARIANT_WORD = r"(nightcore|daycore|spee?d[\s-]*up|slowed(?:\s*(?:\+|&|and)\s*reverb(?:ed)?|\s+down)?)"
# Where the word goes: "Nightcore - Song", "Song (Sped Up)", "Song [Slowed + Reverb Version]", "Song - Nightcore",
# "Song - Nightcore - HD"
VARIANT_PREFIX_PATTERN = re.compile(r"^\s*" + VARIANT_WORD + r"\s*[-–—|:→]\s*", re.IGNORECASE)
VARIANT_BRACKET_PATTERN = re.compile(r"\s*[(\[]\s*" + VARIANT_WORD + r"(?:\s+version)?\s*[)\]]", re.IGNORECASE)
VARIANT_SUFFIX_PATTERN = re.compile(r"\s+[-–—|]\s+" + VARIANT_WORD + r"(?:\s+version)?\s*(?=$|\s[-–—|]\s)", re.IGNORECASE)
VARIANT_PATTERNS = (VARIANT_PREFIX_PATTERN, VARIANT_BRACKET_PATTERN, VARIANT_SUFFIX_PATTERN)

# The variant of the song for the start of the word, as the column keeps it
VARIANT_BY_WORD_START = {
    "nightcore": "nightcore",
    "daycore": "daycore",
    "sped": "sped_up",
    "speed": "sped_up",
    "slowed": "slowed",
}


def read_variant_word(word: str) -> str:
    folded_word = word.lower()
    for start, variant in VARIANT_BY_WORD_START.items():
        if folded_word.startswith(start):
            return variant
    raise ValueError(f"Not a variant word: {word}")


def split_variant(title: str) -> tuple[str, str | None]:
    # The title without the mark of a variant, and the variant; a title that is only the mark is kept as it is
    for pattern in VARIANT_PATTERNS:
        found = pattern.search(title)
        if found is None:
            continue
        stripped_title = (title[:found.start()] + " " + title[found.end():]).strip()
        if stripped_title == "":
            return title, None
        return " ".join(stripped_title.split()), read_variant_word(found.group(1))
    return title, None


class YoutubeEntry:
    # One video as yt-dlp prints it with --dump-json. YouTube is not sure of what a video is: the song takes the title,
    # and what the video says of artists, album and year is only a hint. A nightcore, daycore, sped up or slowed upload
    # says so in its title: the song gets the variant and the title loses the mark

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def get_video_id(self) -> str | None:
        return self.data.get("id")

    def is_available(self) -> bool:
        return self.data.get("title") not in UNAVAILABLE_TITLES

    def read_title(self) -> str:
        # The track of YouTube Music, else the title of the video as it is, else the id
        title = self.data["id"]
        if self.data.get("title"):
            title = self.data["title"]
        if self.data.get("track"):
            title = self.data["track"]
        return title

    def build_title(self) -> str:
        title, variant = split_variant(self.read_title())
        return title[:TITLE_MAX_LENGTH]

    def build_variant(self) -> str | None:
        # The track of YouTube Music can be clean while the title of the video still has the mark
        title, variant = split_variant(self.read_title())
        if variant is None and self.data.get("title"):
            title, variant = split_variant(self.data["title"])
        return variant

    def build_info_hint(self) -> dict[str, Any]:
        # The artists of YouTube Music, else the channel; only what the video has. The title of the hint has no mark
        # either: "Nightcore - Song" would be searched as the song of an artist called Nightcore
        hint = SongHint()
        if self.data.get("title"):
            hint_title, variant = split_variant(self.data["title"])
            hint.title = hint_title
        hint.artists = self.build_hint_artists()
        if self.data.get("album"):
            hint.album = self.data["album"]
        if self.data.get("release_year"):
            hint.release_date = str(self.data["release_year"])
        return hint.to_info_hint()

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
