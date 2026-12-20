from typing import Any

from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_candidate import SongCandidate

from .recording_finder import RECORDING_KIND
from .recording_info import MUSICBRAINZ_PROVIDER, choose_album_release, cut_text, parse_year

# The candidates answered at most, so a search of a common title does not send hundreds
CANDIDATES_LIMIT = 25


def build_credit_names(recording: dict[str, Any]) -> list[str]:
    names = []
    for credit in recording.get("artist-credit") or []:
        names.append(cut_text(credit["name"]))
    return names


def build_album_name(recording: dict[str, Any]) -> str | None:
    release = choose_album_release(recording)
    if release is None:
        return None
    return cut_text(release["release-group"].get("title") or release["title"])


class CandidateBuilder:
    # Turns the recordings of a search into the candidates the user chooses from: the match of the automatic search first,
    # then the rest in the order MusicBrainz answered

    def build_candidates(self, recordings: list[dict[str, Any]], chosen: dict[str, Any] | None) -> list[SongCandidate]:
        ordered = []
        if chosen is not None:
            ordered.append(chosen)
        for recording in recordings:
            if chosen is not None and recording["id"] == chosen["id"]:
                continue
            ordered.append(recording)
        candidates = []
        for recording in ordered[:CANDIDATES_LIMIT]:
            candidates.append(self.build_candidate(recording))
        return candidates

    def build_candidate(self, recording: dict[str, Any]) -> SongCandidate:
        key = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        length = recording.get("length")
        recording_ref = {
            "kind": RECORDING_KIND,
            "id": recording["id"],
        }
        return SongCandidate(
            provider=MUSICBRAINZ_PROVIDER,
            external_id=key.build_external_id(recording_ref),
            title=cut_text(recording["title"]),
            artists=build_credit_names(recording),
            album=build_album_name(recording),
            year=parse_year(recording.get("first-release-date")),
            duration=None if length is None else round(length / 1000),
            note=recording.get("disambiguation") or None,
        )
