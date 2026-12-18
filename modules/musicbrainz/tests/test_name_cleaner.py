import ov_radio.testing.test_environment  # noqa: F401

import unittest
from pathlib import Path

from ov_radio.testing.module_folders import register_external_keys

from ..matching.name_cleaner import (
    build_artist_variants,
    clean_artist,
    clean_title,
    fold_name,
    remove_plain_version,
    split_artists,
)
from ..matching.recording_info import build_link, parse_year

MODULE_DIR = Path(__file__).resolve().parents[1]


class TestNameCleaner(unittest.TestCase):

    def test_a_title_loses_the_noise_of_the_videos(self) -> None:
        cases = {
            "Song One (Official Video)": "Song One",
            "Song One [Official Music Video] | Artist": "Song One",
            "Song - 2011 Remaster": "Song",
            "Song feat. Other": "Song",
            "Song (feat. Other) (Live)": "Song (Live)",
            "Betty Blue \u200b- Changes": "Betty Blue - Changes",
        }
        for title, expected in cases.items():
            self.assertEqual(clean_title(title), expected, msg=title)

    def test_a_named_version_stays_and_a_plain_one_can_go(self) -> None:
        self.assertEqual(clean_title("Song (Remix)"), "Song (Remix)")
        self.assertEqual(clean_title("Song (Acoustic Version)"), "Song (Acoustic Version)")
        self.assertEqual(remove_plain_version("Lights and Sounds (Edit)"), "Lights and Sounds")
        self.assertEqual(remove_plain_version("Song (Acoustic Version)"), "Song (Acoustic Version)")

    def test_an_artist_loses_the_marks_of_its_channel(self) -> None:
        self.assertEqual(clean_artist("ArtistOneVEVO"), "Artist One")
        self.assertEqual(clean_artist("Artist One - Topic"), "Artist One")
        self.assertEqual(clean_artist("Coldplay Official"), "Coldplay")
        self.assertEqual(clean_artist("The Beatles"), "The Beatles")

    def test_a_credit_is_split_in_its_artists(self) -> None:
        self.assertEqual(split_artists("Bunbury & Shuarma"), ["Bunbury", "Shuarma"])
        self.assertEqual(split_artists("Artist feat. Other"), ["Artist", "Other"])
        self.assertEqual(split_artists("Duki x Bizarrap"), ["Duki", "Bizarrap"])
        self.assertEqual(split_artists("Lone Artist"), ["Lone Artist"])

    def test_the_variants_of_an_artist_come_after_its_name(self) -> None:
        self.assertEqual(build_artist_variants("The Beatles"), ["The Beatles", "Beatles"])
        self.assertEqual(build_artist_variants("RiseAgainst"), ["RiseAgainst", "Rise Against"])

    def test_a_folded_name_has_only_letters_and_digits(self) -> None:
        self.assertEqual(fold_name("Héroes del Silencio!"), "heroesdelsilencio")


class TestRecordingInfoHelpers(unittest.TestCase):

    def setUp(self) -> None:
        # The links are read with the keys of the module, as the registry gives them
        register_external_keys(MODULE_DIR)

    def test_the_year_is_the_first_four_digits(self) -> None:
        self.assertEqual(parse_year("2010-05-01"), 2010)
        self.assertIsNone(parse_year(None))
        self.assertIsNone(parse_year("bad"))

    def test_links_give_the_ids_of_their_sites(self) -> None:
        self.assertEqual(build_link("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), {
            "provider": "youtube.com",
            "external_id": "dQw4w9WgXcQ",
            "extras": {},
        })
        self.assertEqual(build_link("https://youtu.be/dQw4w9WgXcQ")["external_id"], "dQw4w9WgXcQ")
        self.assertEqual(build_link("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"), {
            "provider": "spotify.com",
            "external_id": "track:4uLU6hMCjMI75M1A2tKUQC",
            "extras": {},
        })
        self.assertIsNone(build_link("https://open.spotify.com/album/4uLU6hMCjMI75M1A2tKUQC"))
        self.assertIsNone(build_link("https://vimeo.com/1"))
        self.assertIsNone(build_link("https://example.com/x"))


if __name__ == "__main__":
    unittest.main()
