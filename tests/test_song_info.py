import json
import unittest

from ov_radio.memory_models.album_credit import AlbumCredit
from ov_radio.memory_models.artist_credit import ArtistCredit
from ov_radio.memory_models.external_id import ExternalId
from ov_radio.memory_models.song_info import SongInfo


def make_full_info() -> SongInfo:
    return SongInfo(
        title="Luna",
        variant="Live",
        artists=[
            ArtistCredit(name="Camilo", role="main", is_primary=True, external_ids=[ExternalId("musicbrainz", "a1", {"type": "artist"})]),
            ArtistCredit(name="Someone", role="featured"),
        ],
        album=AlbumCredit(
            name="Mis manos",
            type="album",
            artists=[ArtistCredit(name="Camilo", is_primary=True)],
            disc=1,
            track=4,
            disc_count=2,
            track_count=12,
            year=2026,
            release_date="2026-03",
            external_ids=[ExternalId("musicbrainz", "r1", {"type": "release"})],
        ),
        duration=215,
        release_date="2026-03-14",
        genres=["pop", "latin"],
        isrc="USRC17607839",
        explicit=False,
        language="es",
        cover_url="https://example.test/cover.jpg",
        external_ids=[ExternalId("youtube", "aaaaaaaaaaa"), ExternalId("isrc", "USRC17607839")],
        raw="Camilo - Luna (Live)",
        trust="structured",
    )


class TestSongInfo(unittest.TestCase):
    def test_everything_is_optional_and_empty_by_default(self) -> None:
        info = SongInfo()

        self.assertIsNone(info.title)
        self.assertIsNone(info.album)
        self.assertEqual(info.artists, [])
        self.assertEqual(info.genres, [])
        self.assertEqual(info.external_ids, [])
        self.assertEqual(info.trust, "raw")

    def test_to_dict_and_from_dict_round_trip(self) -> None:
        info = make_full_info()

        self.assertEqual(SongInfo.from_dict(info.to_dict()), info)

    def test_to_dict_is_plain_json(self) -> None:
        data = make_full_info().to_dict()

        # It is what songs.info_hint stores: it survives a trip through JSON text unchanged
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(data["artists"][0]["external_ids"][0], {"provider": "musicbrainz", "external_id": "a1", "extras": {"type": "artist"}})
        self.assertEqual(data["album"]["release_date"], "2026-03")

    def test_unknown_keys_are_ignored_and_missing_keys_default(self) -> None:
        info = SongInfo.from_dict({"title": "Luna", "something_new": 1, "artists": [{"name": "Camilo", "future": True}]})

        self.assertEqual(info.title, "Luna")
        self.assertEqual(info.artists, [ArtistCredit(name="Camilo")])
        self.assertIsNone(info.album)
        self.assertEqual(info.trust, "raw")

    def test_an_empty_dict_is_an_empty_info(self) -> None:
        self.assertEqual(SongInfo.from_dict({}), SongInfo())

    def test_none_values_of_lists_are_empty_lists(self) -> None:
        info = SongInfo.from_dict({"artists": None, "genres": None, "external_ids": None, "album": None})

        self.assertEqual(info, SongInfo())

    def test_nothing_is_shared_with_the_dict(self) -> None:
        info = make_full_info()
        data = info.to_dict()
        data["genres"].append("rock")
        data["external_ids"][0]["extras"]["x"] = 1

        self.assertEqual(info.genres, ["pop", "latin"])
        self.assertEqual(info.external_ids[0].extras, {})


if __name__ == "__main__":
    unittest.main()
