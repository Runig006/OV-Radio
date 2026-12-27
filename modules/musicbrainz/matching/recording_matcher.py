from typing import Any

from ov_radio.casts.searchable import fold_for_search

from .name_cleaner import (
    PLAIN_VERSION_WORDS,
    build_artist_variants,
    clean_title,
    find_version_words,
    fold_name,
    remove_plain_version,
)
from .recording_info import NO_ALBUM_RANK, OWN_SOUNDTRACK_RANK, best_album_rank
from .song_clue import SongClue

# How far the length of a recording can be from the duration of the song, in seconds
DURATION_TOLERANCE_SECONDS = 5
# A music video can last a few seconds more than the song of the album
NEAR_DURATION_TOLERANCE_SECONDS = 10
# The tiers of a matching recording, the first element of its sort key; lower is better
TIER_VALID_ALBUM = 0
TIER_NEAR_OWN_ALBUM = 1
TIER_NO_ALBUM = 2

OFFICIAL_STATUS = "Official"
# A track of a DJ mix says 'part of "..." DJ-mix' in its disambiguation; the hyphen folds to a space
DJ_MIX_PHRASE = " dj mix "


def credited_names(recording: dict[str, Any]) -> list[str]:
    # Each credit by its own name, its artist and the aliases of the artist; then the whole credit
    names = []
    joined = ""
    for credit in recording.get("artist-credit") or []:
        names.append(credit["name"])
        names.append(credit["artist"]["name"])
        for alias in credit["artist"].get("aliases") or []:
            names.append(alias["name"])
        joined += credit["name"] + (credit.get("joinphrase") or "")
    if joined != "":
        names.append(joined)
    return names


def folded_variants(name: str) -> list[str]:
    folded_names: list[str] = []
    for variant in build_artist_variants(name):
        folded_names.append(fold_name(variant))
    return folded_names


class RecordingMatcher:
    # Decides which MusicBrainz recording of the search is the song

    def is_title_and_artist(self, recording: dict[str, Any], clue: SongClue) -> bool:
        recording_title = fold_name(remove_plain_version(clean_title(recording["title"])))
        if recording_title != fold_name(remove_plain_version(clue.title)):
            return False
        clue_names: list[str] = []
        for artist in clue.artists:
            clue_names.extend(folded_variants(artist))
        for name in credited_names(recording):
            for folded in folded_variants(name):
                if folded in clue_names:
                    return True
        return False

    def is_whole_title(self, recording: dict[str, Any], clue: SongClue) -> bool:
        return fold_name(clean_title(recording["title"])) == fold_name(clue.title)

    def is_dj_mix_track(self, recording: dict[str, Any]) -> bool:
        padded = " " + fold_for_search(recording.get("disambiguation") or "") + " "
        return DJ_MIX_PHRASE in padded

    def is_same_version(self, recording: dict[str, Any], clue: SongClue) -> bool:
        recording_words = find_version_words(recording.get("disambiguation") or "")
        recording_words.update(find_version_words(recording["title"]))
        recording_words.difference_update(PLAIN_VERSION_WORDS)
        return recording_words.issubset(find_version_words(clue.title))

    def find_tier(self, recording: dict[str, Any], duration: float) -> int | None:
        length = recording.get("length")
        if length is None:
            return None
        difference = abs(length / 1000 - duration)
        album_rank = best_album_rank(recording)
        if difference <= DURATION_TOLERANCE_SECONDS:
            if album_rank < NO_ALBUM_RANK:
                return TIER_VALID_ALBUM
            return TIER_NO_ALBUM
        if difference <= NEAR_DURATION_TOLERANCE_SECONDS and album_rank <= OWN_SOUNDTRACK_RANK:
            return TIER_NEAR_OWN_ALBUM
        return None

    def is_match(self, recording: dict[str, Any], clue: SongClue, duration: float) -> bool:
        if not self.is_title_and_artist(recording, clue):
            return False
        if self.is_dj_mix_track(recording):
            return False
        if not self.is_same_version(recording, clue):
            return False
        return self.find_tier(recording, duration) is not None

    def has_official_release(self, recording: dict[str, Any]) -> bool:
        for release in recording.get("releases") or []:
            if release.get("status") == OFFICIAL_STATUS:
                return True
        return False

    def sort_key(
        self,
        recording: dict[str, Any],
        clue: SongClue,
        duration: float,
        tier: int,
    ) -> tuple[int, int, int, int, int, int, str, float, str]:
        # Best first: the tier, not a video, the whole title, the best album, official, with a date, the earliest, the closest
        # duration, then the id
        video = 1 if recording.get("video") else 0
        whole_title = 0 if self.is_whole_title(recording, clue) else 1
        album_rank = best_album_rank(recording)
        official = 0 if self.has_official_release(recording) else 1
        date = recording.get("first-release-date")
        missing_date = 1 if not date else 0
        difference = abs(recording["length"] / 1000 - duration)
        return (tier, video, whole_title, album_rank, official, missing_date, date or "", difference, recording["id"])

    def choose_recording(self, recordings: list[dict[str, Any]], clue: SongClue, duration: float) -> dict[str, Any] | None:
        best = None
        best_key = None
        for recording in recordings:
            if not self.is_match(recording, clue, duration):
                continue
            tier = self.find_tier(recording, duration)
            if tier is None:
                continue
            key = self.sort_key(recording, clue, duration, tier)
            if best_key is None or key < best_key:
                best = recording
                best_key = key
        return best

    def count_title_and_artist(self, recordings: list[dict[str, Any]], clue: SongClue) -> int:
        count = 0
        for recording in recordings:
            if self.is_title_and_artist(recording, clue):
                count += 1
        return count

    def describe_failure(self, recordings: list[dict[str, Any]], clue: SongClue, duration: float) -> str:
        artist = ", ".join(clue.artists)
        count = self.count_title_and_artist(recordings, clue)
        if count == 0:
            return "MusicBrainz has no '" + clue.title + "' by " + artist
        return (
            str(count)
            + " recordings of '"
            + clue.title
            + "' by "
            + artist
            + ", none lasts "
            + str(round(duration))
            + " s"
        )
