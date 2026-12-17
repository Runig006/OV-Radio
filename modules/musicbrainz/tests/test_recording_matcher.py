import ov_radio.testing.test_environment  # noqa: F401

import unittest
from typing import Any

from ..matching.recording_matcher import RecordingMatcher
from ..matching.song_clue import SongClue

ARTIST_ID = "aaaaaaaa-0000-0000-0000-000000000001"
OTHER_ARTIST_ID = "aaaaaaaa-0000-0000-0000-000000000002"


def make_release(primary_type: str, secondary_types: list[str], date: str, own: bool = True) -> dict[str, Any]:
    release = {
        "status": "Official",
        "date": date,
        "release-group": {
            "id": "group-" + primary_type + date,
            "primary-type": primary_type,
            "secondary-types": secondary_types,
            "first-release-date": date,
        },
    }
    if not own:
        release["artist-credit"] = [{"artist": {"id": OTHER_ARTIST_ID}}]
    return release


def make_recording(recording_id: str, title: str, seconds: float, releases: list[dict[str, Any]],
                   **fields: Any) -> dict[str, Any]:
    recording = {
        "id": recording_id,
        "title": title,
        "length": int(seconds * 1000),
        "artist-credit": [{"name": "Ada", "joinphrase": "", "artist": {"id": ARTIST_ID, "name": "Ada"}}],
        "releases": releases,
    }
    recording.update(fields)
    return recording


class TestRecordingMatcher(unittest.TestCase):

    def setUp(self) -> None:
        self.matcher = RecordingMatcher()
        self.clue = SongClue("Song", ["Ada"])
        self.album = make_release("Album", [], "2010-01-01")

    def test_title_artist_and_length_make_a_match(self) -> None:
        self.assertTrue(self.matcher.is_match(make_recording("a", "Song", 200, [self.album]), self.clue, 203))
        self.assertFalse(self.matcher.is_match(make_recording("b", "Other", 200, [self.album]), self.clue, 200))
        self.assertFalse(self.matcher.is_match(make_recording("c", "Song", 230, [self.album]), self.clue, 200))
        other_artist = make_recording("d", "Song", 200, [self.album])
        other_artist["artist-credit"][0]["artist"]["name"] = "Bo"
        other_artist["artist-credit"][0]["name"] = "Bo"
        self.assertFalse(self.matcher.is_match(other_artist, self.clue, 200))

    def test_an_own_album_allows_a_longer_video(self) -> None:
        on_album = make_recording("a", "Song", 200, [self.album])
        without_album = make_recording("b", "Song", 200, [])
        self.assertTrue(self.matcher.is_match(on_album, self.clue, 208))
        self.assertFalse(self.matcher.is_match(without_album, self.clue, 208))

    def test_another_version_or_a_dj_mix_is_not_the_song(self) -> None:
        remix = make_recording("a", "Song (Remix)", 200, [self.album])
        mixed = make_recording("b", "Song", 200, [self.album], disambiguation='part of "Club" DJ-mix')
        self.assertFalse(self.matcher.is_match(remix, self.clue, 200))
        self.assertFalse(self.matcher.is_match(mixed, self.clue, 200))
        self.assertTrue(self.matcher.is_match(remix, SongClue("Song (Remix)", ["Ada"]), 200))

    def test_the_best_recording_is_on_an_album_official_and_the_earliest(self) -> None:
        single = make_recording("a", "Song", 200, [make_release("Single", [], "2009-01-01")])
        later_album = make_recording("b", "Song", 200, [make_release("Album", [], "2012-01-01")], **{"first-release-date": "2012-01-01"})
        album = make_recording("c", "Song", 200, [self.album], **{"first-release-date": "2010-01-01"})
        video = make_recording("d", "Song", 200, [self.album], video=True, **{"first-release-date": "2005-01-01"})
        chosen = self.matcher.choose_recording([single, later_album, video, album], self.clue, 200)
        self.assertEqual(chosen["id"], "c")
        self.assertIsNone(self.matcher.choose_recording([make_recording("e", "Song", 400, [])], self.clue, 200))

    def test_a_failure_says_why(self) -> None:
        self.assertEqual(self.matcher.describe_failure([], self.clue, 200), "MusicBrainz has no 'Song' by Ada")
        recordings = [make_recording("a", "Song", 400, []), make_recording("b", "Song", 500, [])]
        self.assertEqual(self.matcher.describe_failure(recordings, self.clue, 200),
                         "2 recordings of 'Song' by Ada, none lasts 200 s")


if __name__ == "__main__":
    unittest.main()
