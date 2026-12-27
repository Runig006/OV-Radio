from dataclasses import dataclass
from typing import Any

from ov_radio.models.song import Song
from ov_radio.modules.songs.song_hint import SongHint

from ..clients.musicbrainz_client import MusicbrainzClient
from .clue_builder import build_song_clues, build_written_clues
from .name_cleaner import build_artist_variants, clean_title, fold_name, remove_plain_version
from .recording_info import MUSICBRAINZ_PROVIDER, RECORDING_KEY_TYPE, RecordingInfo
from .recording_matcher import RecordingMatcher
from .song_clue import SongClue

NO_FILE_TEXT = "The song has no file to measure: its length cannot be matched"


@dataclass
class RecordingSearch:
    # What the search of a song found: the recording the matcher chose (None when it chose none), every recording seen
    # without repeats in the order they came, and why none was chosen ("" when one was)
    chosen: dict[str, Any] | None
    recordings: list[dict[str, Any]]
    failure: str


def build_search_artists(artists: list[str]) -> list[str]:
    # The variants of every artist of the clue, without repeats
    names: list[str] = []
    for artist in artists:
        for variant in build_artist_variants(artist):
            if variant not in names:
                names.append(variant)
    return names


def find_given_recording_id(song: Song, module_name: str) -> str | None:
    # A recording the user or another module gave the song; the ones of this module come from a match that may be wrong
    for external_id in song.external_ids:
        if external_id.provider != MUSICBRAINZ_PROVIDER or external_id.source == module_name:
            continue
        if external_id.key_type == RECORDING_KEY_TYPE:
            return external_id.external_id
    return None


class RecordingFinder:
    # Finds the MusicBrainz recording of a song: the one search that the automatic tagging and the search by hand share

    def __init__(self, client: MusicbrainzClient) -> None:
        self.client = client
        self.matcher = RecordingMatcher()

    async def search_song(self, song: Song, duration: float | None) -> RecordingSearch:
        # duration is the length of the file of the song, None when it has no file. The ISRC is searched first, then each
        # clue in a cascade, stopping at the first recording the matcher chooses: the title with the artists and the album,
        # the title with the artists, the title alone. A song without artists is searched by its title, whatever comes
        # out; the matcher still needs an artist to choose
        clues = build_song_clues(song)
        if not clues:
            clues = [SongClue(clean_title(song.title), [])]
        return await self.search_clues(clues, SongHint.from_info_hint(song.info_hint).isrc, duration)

    async def search_written(self, song: Song, written: SongHint, duration: float | None) -> RecordingSearch:
        # The search by hand with what the user wrote in place of what the song has: no ISRC, only the written clues
        return await self.search_clues(build_written_clues(song, written), None, duration)

    async def search_clues(self, clues: list[SongClue], isrc: str | None, duration: float | None) -> RecordingSearch:
        recordings: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        if isrc:
            isrc_recordings = await self.client.search_recordings_by_isrc(isrc)
            self.add_new_recordings(recordings, seen_ids, isrc_recordings)
            chosen = self.choose_by_clues(isrc_recordings, clues, duration)
            if chosen is not None:
                return RecordingSearch(chosen, recordings, "")

        # The title alone is searched once for the whole song
        answers_by_title: dict[str, list[dict[str, Any]]] = {}
        failures_with_recordings: list[str] = []
        failures: list[str] = []
        for clue in clues:
            search_title = remove_plain_version(clue.title)
            if clue.album:
                album_recordings = await self.client.search_recordings(search_title, build_search_artists(clue.artists),
                                                                       clue.album)
                self.add_new_recordings(recordings, seen_ids, album_recordings)
                chosen = self.choose_for_clue(album_recordings, clue, duration)
                if chosen is not None:
                    return RecordingSearch(chosen, recordings, "")
            artist_recordings = await self.client.search_recordings(search_title, build_search_artists(clue.artists))
            self.add_new_recordings(recordings, seen_ids, artist_recordings)
            chosen = self.choose_for_clue(artist_recordings, clue, duration)
            if chosen is not None:
                return RecordingSearch(chosen, recordings, "")
            if self.matcher.count_title_and_artist(artist_recordings, clue) == 0:
                title_recordings = await self.search_by_title(search_title, answers_by_title)
                self.add_new_recordings(recordings, seen_ids, title_recordings)
                chosen = self.choose_for_clue(title_recordings, clue, duration)
                if chosen is not None:
                    return RecordingSearch(chosen, recordings, "")
                if self.matcher.count_title_and_artist(title_recordings, clue) > 0:
                    artist_recordings = title_recordings
            text = self.describe_clue_failure(artist_recordings, clue, duration)
            if self.matcher.count_title_and_artist(artist_recordings, clue) > 0:
                failures_with_recordings.append(text)
            failures.append(text)
        return RecordingSearch(None, recordings, self.pick_failure(failures_with_recordings, failures))

    async def read_recording_info(self, recording_id: str) -> RecordingInfo:
        answer = await self.client.read_recording(recording_id)
        return RecordingInfo(answer)

    def choose_for_clue(self, recordings: list[dict[str, Any]], clue: SongClue, duration: float | None) -> dict[str, Any] | None:
        # Without the length of the file the matcher has nothing to compare, so nothing is chosen
        if duration is None:
            return None
        return self.matcher.choose_recording(recordings, clue, duration)

    def choose_by_clues(self, recordings: list[dict[str, Any]], clues: list[SongClue],
                        duration: float | None) -> dict[str, Any] | None:
        for clue in clues:
            chosen = self.choose_for_clue(recordings, clue, duration)
            if chosen is not None:
                return chosen
        return None

    def describe_clue_failure(self, recordings: list[dict[str, Any]], clue: SongClue, duration: float | None) -> str:
        if duration is None:
            return NO_FILE_TEXT
        return self.matcher.describe_failure(recordings, clue, duration)

    def add_new_recordings(self, recordings: list[dict[str, Any]], seen_ids: set[str],
                           found: list[dict[str, Any]]) -> None:
        for recording in found:
            if recording["id"] in seen_ids:
                continue
            seen_ids.add(recording["id"])
            recordings.append(recording)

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

    def pick_failure(self, failures_with_recordings: list[str], failures: list[str]) -> str:
        # The first clue whose search had recordings explains better than the rest
        if failures_with_recordings:
            return failures_with_recordings[0]
        return failures[0]
