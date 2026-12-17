import re
import unicodedata

from ov_radio.casts.searchable import fold_for_search

# Folded words that tell a version of a song: "Song (Live)" is not "Song"
VERSION_WORDS = frozenset(
    [
        "live",
        "remix",
        "acoustic",
        "cover",
        "karaoke",
        "instrumental",
        "demo",
        "edit",
        "mix",
        "version",
        "sped",
        "slowed",
        "nightcore",
        "vivo",
        "directo",
        "acustico",
        "acustica",
        "8d",
    ]
)

# Folded words of the uploads' extras: "(Official Video)" is not part of the title
NOISE_WORDS = frozenset(
    [
        "official",
        "oficial",
        "video",
        "videoclip",
        "clip",
        "audio",
        "lyric",
        "lyrics",
        "letra",
        "visualizer",
        "visualiser",
        "hd",
        "hq",
        "4k",
        "remaster",
        "remastered",
        "remasterizado",
        "explicit",
        "mv",
        "soundtrack",
        "ost",
    ]
)

# Folded words of the plain versions of a release: "Song (Edit)" is "Song", "Song (DJ X Remix)" is not
PLAIN_VERSION_WORDS = frozenset(
    [
        "album",
        "single",
        "radio",
        "original",
        "extended",
        "full",
        "edit",
        "version",
        "mix",
        "main",
        "studio",
    ]
)

# Words that end an artist's name on an upload channel: "brittnicolemusic" is "brittnicole"
ARTIST_SUFFIXES = ("music", "band", "tv", "channel", "official", "oficial")
MIN_NAME_LETTERS = 3
THE_PREFIX = "the "

# Words that join the names of a credit: "Crush 40 & X", "Artist feat. Other"
ARTIST_JOIN_PATTERN = re.compile(r",|&|/| x | vs\.? | and | y | feat\.? | ft\.? ", re.IGNORECASE)

# A (...) or [...] segment, its text in group 1
BRACKET_PATTERN = re.compile(r"[(\[]([^()\[\]]*)[)\]]")
FEATURING_BRACKET_PATTERN = re.compile(r"\s*[(\[]\s*(?:feat|ft|featuring)\b[^)\]]*[)\]]", re.IGNORECASE)
FEATURING_TRAILING_PATTERN = re.compile(r"\s+(?:feat|ft|featuring)\.?\s+.*$", re.IGNORECASE)
PIPE_TRAILING_PATTERN = re.compile(r"\s+\|.*$")
REMASTER_TRAILING_PATTERN = re.compile(r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?\s*$", re.IGNORECASE)
# The last " - " / " – " / " — " segment of a text, its text in group 1
TRAILING_SEGMENT_PATTERN = re.compile(r"\s+[-–—]\s+((?:(?!\s[-–—]\s).)*)$")

TOPIC_SUFFIX_PATTERN = re.compile(r"\s+-\s+Topic$")
VEVO_SUFFIX = "VEVO"
OFFICIAL_SUFFIX_PATTERN = re.compile(r"\s+(?:official|oficial)$", re.IGNORECASE)
CAMEL_CASE_PATTERN = re.compile(r"(?<=[a-z])(?=[A-Z])")


def find_version_words(text: str) -> set[str]:
    words = set(fold_for_search(text).split())
    return words.intersection(VERSION_WORDS)


def remove_invisible(text: str) -> str:
    # Format characters (marks, zero width spaces...) are invisible: "Betty Blue ‎– Changes"
    characters = []
    for character in text:
        if unicodedata.category(character) == "Cf":
            continue
        characters.append(character)
    return "".join(characters)


def remove_noise_segment(match: re.Match[str]) -> str:
    # A segment with a noise word goes, unless it names a version; "version" alone does not count next to noise
    words = set(fold_for_search(match.group(1)).split())
    if not words.intersection(NOISE_WORDS):
        return match.group(0)
    versions = words.intersection(VERSION_WORDS)
    versions.discard("version")
    if versions:
        return match.group(0)
    return ""


def remove_plain_segment(match: re.Match[str]) -> str:
    # A segment whose words are only plain version words goes: "(Extended Mix)"
    words = set(fold_for_search(match.group(1)).split())
    if words and words.issubset(PLAIN_VERSION_WORDS):
        return ""
    return match.group(0)


def clean_title(title: str) -> str:
    visible = remove_invisible(title)
    cleaned = FEATURING_BRACKET_PATTERN.sub("", visible)
    cleaned = BRACKET_PATTERN.sub(remove_noise_segment, cleaned)
    cleaned = FEATURING_TRAILING_PATTERN.sub("", cleaned)
    cleaned = PIPE_TRAILING_PATTERN.sub("", cleaned)
    cleaned = REMASTER_TRAILING_PATTERN.sub("", cleaned)
    cleaned = TRAILING_SEGMENT_PATTERN.sub(remove_noise_segment, cleaned)
    cleaned = " ".join(cleaned.split())
    if cleaned == "":
        return visible
    return cleaned


def remove_plain_version(title: str) -> str:
    # "Lights and Sounds (Edit)" is "Lights and Sounds"; a version with a name of its own stays
    cleaned = BRACKET_PATTERN.sub(remove_plain_segment, title)
    cleaned = TRAILING_SEGMENT_PATTERN.sub(remove_plain_segment, cleaned)
    cleaned = " ".join(cleaned.split())
    if cleaned == "":
        return title
    return cleaned


def clean_artist(artist: str) -> str:
    cleaned = TOPIC_SUFFIX_PATTERN.sub("", artist)
    if cleaned.endswith(VEVO_SUFFIX):
        cleaned = cleaned.removesuffix(VEVO_SUFFIX)
        cleaned = CAMEL_CASE_PATTERN.sub(" ", cleaned)
    cleaned = OFFICIAL_SUFFIX_PATTERN.sub("", cleaned).strip()
    if cleaned == "":
        return artist
    return cleaned


def split_artists(artist: str) -> list[str]:
    names: list[str] = []
    for part in ARTIST_JOIN_PATTERN.split(artist):
        cleaned = part.strip()
        if cleaned == "":
            continue
        names.append(cleaned)
    if len(names) < 2:
        return [artist]
    return names


def add_variant(variants: list[str], candidate: str) -> None:
    cleaned = candidate.strip()
    if cleaned == "" or cleaned in variants:
        return
    variants.append(cleaned)


def split_camel_case(name: str) -> str:
    # "RiseAgainst" is "Rise Against"; a name with spaces is left as it is
    if " " in name:
        return name
    return CAMEL_CASE_PATTERN.sub(" ", name)


def remove_the_prefix(name: str) -> str:
    if name[:len(THE_PREFIX)].casefold() == THE_PREFIX:
        return name[len(THE_PREFIX):]
    return name


def remove_artist_suffix(name: str) -> str:
    if " " in name:
        return name
    lowered = name.casefold()
    for suffix in ARTIST_SUFFIXES:
        if not lowered.endswith(suffix):
            continue
        rest = name[: len(name) - len(suffix)]
        if len(rest) >= MIN_NAME_LETTERS:
            return rest
    return name


def build_artist_variants(artist: str) -> list[str]:
    # The name first, then the other forms a credit or a channel may use for the same artist
    variants: list[str] = []
    add_variant(variants, artist)
    add_variant(variants, split_camel_case(artist))
    for variant in list(variants):
        add_variant(variants, remove_the_prefix(variant))
    for variant in list(variants):
        add_variant(variants, remove_artist_suffix(variant))
    return variants


def fold_name(text: str) -> str:
    folded = fold_for_search(text).replace(" ", "")
    if folded == "":
        return text.casefold().strip()
    return folded
