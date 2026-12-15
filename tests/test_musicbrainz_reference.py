import unittest

from ov_radio.exceptions import InvalidReference
from ov_radio.utils.musicbrainz_reference import parse_musicbrainz_reference

ARTIST_ID = "5b11f4ce-a62d-471e-81fc-a69a8278c7da"
RELEASE_ID = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
GROUP_ID = "9162580e-5df4-32de-80cc-f45a8d8a9b1d"


class ParseMusicBrainzReferenceTest(unittest.TestCase):
    # Pure parsing: no network, no database

    def test_bare_id_has_no_entity(self) -> None:
        self.assertEqual(parse_musicbrainz_reference(ARTIST_ID), (None, ARTIST_ID))

    def test_bare_id_is_lowercased_and_stripped(self) -> None:
        self.assertEqual(parse_musicbrainz_reference("  " + ARTIST_ID.upper() + "\n"), (None, ARTIST_ID))

    def test_link_gives_entity_and_id(self) -> None:
        self.assertEqual(
            parse_musicbrainz_reference("https://musicbrainz.org/artist/" + ARTIST_ID),
            ("artist", ARTIST_ID),
        )

    def test_release_and_release_group_links(self) -> None:
        self.assertEqual(
            parse_musicbrainz_reference("https://musicbrainz.org/release/" + RELEASE_ID),
            ("release", RELEASE_ID),
        )
        self.assertEqual(
            parse_musicbrainz_reference("https://musicbrainz.org/release-group/" + GROUP_ID),
            ("release-group", GROUP_ID),
        )

    def test_beta_host_www_and_no_scheme(self) -> None:
        self.assertEqual(
            parse_musicbrainz_reference("https://beta.musicbrainz.org/artist/" + ARTIST_ID),
            ("artist", ARTIST_ID),
        )
        self.assertEqual(
            parse_musicbrainz_reference("www.musicbrainz.org/artist/" + ARTIST_ID),
            ("artist", ARTIST_ID),
        )
        self.assertEqual(
            parse_musicbrainz_reference("musicbrainz.org/artist/" + ARTIST_ID.upper()),
            ("artist", ARTIST_ID),
        )

    def test_more_path_query_and_fragment_are_ignored(self) -> None:
        text = "https://musicbrainz.org/release/" + RELEASE_ID + "/details?x=1#tracklist"
        self.assertEqual(parse_musicbrainz_reference(text), ("release", RELEASE_ID))

    def test_wrong_host_is_invalid(self) -> None:
        with self.assertRaises(InvalidReference) as context:
            parse_musicbrainz_reference("https://example.com/artist/" + ARTIST_ID)
        self.assertEqual(context.exception.code, "invalid")

    def test_other_entity_is_invalid(self) -> None:
        with self.assertRaises(InvalidReference) as context:
            parse_musicbrainz_reference("https://musicbrainz.org/recording/" + RELEASE_ID)
        self.assertEqual(context.exception.code, "invalid")

    def test_text_is_invalid(self) -> None:
        for text in ["", "hola", "artist/" + ARTIST_ID, "https://musicbrainz.org/artist/nope",
                     "https://musicbrainz.org/artist/", "ftp://musicbrainz.org/artist/" + ARTIST_ID]:
            with self.subTest(text=text), self.assertRaises(InvalidReference) as context:
                parse_musicbrainz_reference(text)
            self.assertEqual(context.exception.code, "invalid")


if __name__ == "__main__":
    unittest.main()
