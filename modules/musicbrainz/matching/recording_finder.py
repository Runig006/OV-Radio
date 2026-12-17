from typing import Any

from ov_radio.models.song import Song

from ..clients.musicbrainz_client import MusicbrainzClient
from .clue_builder import build_song_clues
from .name_cleaner import build_artist_variants, fold_name, remove_plain_version
from .recording_info import RecordingInfo
from .recording_matcher import RecordingMatcher
from .song_clue import SongClue


def build_search_artists(artists: list[str]) -> list[str]:
    # The variants of every artist of the clue, without repeats
    names: list[str] = []
    for artist in artists:
        for variant in build_artist_variants(artist):
            if variant not in names:
                names.append(variant)
    return names


class RecordingFinder:
    # Finds the MusicBrainz recording of a song, and says why not when there is none

    def __init__(self, client: MusicbrainzClient) -> None:
        self.client = client
        self.matcher = RecordingMatcher()

    async def find_recording(self, song: Song) -> tuple[RecordingInfo | None, str | None]:
        if song.duration is None:
            return None, "The song has no duration to compare"
        clues = build_song_clues(song)
        if not clues:
            return None, "No artist to look for"
        hint = song.info_hint or {}
        isrc = hint.get("isrc")
        if isrc:
            info = await self.find_by_isrc(isrc, clues, song.duration)
            if info is not None:
                return info, None
        failures = []
        # The title alone is searched once for the whole song
        answers_by_title: dict[str, list[dict[str, Any]]] = {}
        for clue in clues:
            search_title = remove_plain_version(clue.title)
            recordings = await self.client.search_recordings(search_title, build_search_artists(clue.artists))
            chosen = self.matcher.choose_recording(recordings, clue, song.duration)
            if chosen is not None:
                answer = await self.client.read_recording(chosen["id"])
                return RecordingInfo(answer), None
            if self.matcher.count_title_and_artist(recordings, clue) == 0:
                title_recordings = await self.search_by_title(search_title, answers_by_title)
                chosen = self.matcher.choose_recording(title_recordings, clue, song.duration)
                if chosen is not None:
                    answer = await self.client.read_recording(chosen["id"])
                    return RecordingInfo(answer), None
                if self.matcher.count_title_and_artist(title_recordings, clue) > 0:
                    recordings = title_recordings
            had_recordings = self.matcher.count_title_and_artist(recordings, clue) > 0
            failures.append((had_recordings, self.matcher.describe_failure(recordings, clue, song.duration)))
        return None, self.pick_failure(failures)

    async def search_by_title(
        self,
        title: str,
        answers_by_title: dict[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        # Artists whose main name is in another script: the matcher still checks their names and aliases
        key = fold_name(title)
        if key not in answers_by_title:
            answers_by_title[key] = await self.client.search_recordings(title, [])
        return answers_by_title[key]

    async def find_by_isrc(self, isrc: str, clues: list[SongClue], duration: int) -> RecordingInfo | None:
        recordings = await self.client.search_recordings_by_isrc(isrc)
        for clue in clues:
            chosen = self.matcher.choose_recording(recordings, clue, duration)
            if chosen is not None:
                answer = await self.client.read_recording(chosen["id"])
                return RecordingInfo(answer)
        return None

    def pick_failure(self, failures: list[tuple[bool, str]]) -> str:
        # The first clue whose search had recordings explains better than the rest
        for failure in failures:
            if failure[0]:
                return failure[1]
        return failures[0][1]
