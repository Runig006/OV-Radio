from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from typing import Any
from unittest import mock

from sqlalchemy import func, select
from ytmusicapi.exceptions import YTMusicServerError

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.testing.catalog_samples import SAMPLE_DURATION, create_artist, create_song, make_external_id
from ov_radio.testing.database_test_case import DatabaseTestCase

from ..accounts.youtube_account import YoutubeAccount
from ..songs import youtube_finder as finder_module
from ..songs.youtube_finder import FOUND_LIMIT, MUSIC_VIDEO_TYPE_ATV, YoutubeFinder
from ..youtube_module import YoutubeModule

MODULE_NAME = "youtube"
PROVIDER = "youtube.com"
SECRET = "very-secret-value"
SAPISID = "sapisid-secret-value"
SIGNED_OUT_ERROR = "Server returned HTTP 401: Unauthorized.\nRequest had invalid authentication credentials."
ACCOUNT_COOKIES = "# Netscape HTTP Cookie File\n" + "\n".join([
    "\t".join([".youtube.com", "TRUE", "/", "TRUE", "2000000000", "SID", SECRET]),
    "\t".join([".youtube.com", "TRUE", "/", "TRUE", "2000000000", "__Secure-3PAPISID", SAPISID]),
]) + "\n"


class FakeMusic:
    # YTMusic without the internet: answers the results it was given and remembers what it was asked

    def __init__(self, results: list[dict[str, Any]], tracks: list[dict[str, Any]] | None = None,
                 tracks_by_video_id: dict[str, list[dict[str, Any]]] | None = None) -> None:
        # tracks is the radio of every video that is not in tracks_by_video_id
        self.results = results
        self.tracks = tracks or []
        self.tracks_by_video_id = tracks_by_video_id or {}
        self.calls: list[str] = []
        self.watch_calls: list[tuple[str, bool, int]] = []

    def search(self, query: str, filter: str, limit: int) -> list[dict[str, Any]]:
        self.calls.append(query)
        return self.results

    def get_watch_playlist(self, videoId: str, radio: bool, limit: int) -> dict[str, Any]:
        self.watch_calls.append((videoId, radio, limit))
        return {"tracks": self.tracks_by_video_id.get(videoId, self.tracks)}


class FailingMusic(FakeMusic):
    # The YTMusic of an account whose radio fails with the error it was given

    def __init__(self, failure: Exception) -> None:
        super().__init__([])
        self.failure = failure

    def get_watch_playlist(self, videoId: str, radio: bool, limit: int) -> dict[str, Any]:
        raise self.failure


class HalfFailingMusic(FakeMusic):
    # YTMusic whose radio of the video broken fails, and answers the others
    def get_watch_playlist(self, videoId: str, radio: bool, limit: int) -> dict[str, Any]:
        if videoId == "broken":
            raise YTMusicServerError("Server returned HTTP 500: Internal Server Error.\nTry later")
        return super().get_watch_playlist(videoId, radio, limit)


def build_result(video_id: str, title: str = "Stored", artist: str = "Ada", duration: int = SAMPLE_DURATION,
                 video_type: str = MUSIC_VIDEO_TYPE_ATV) -> dict[str, Any]:
    artist_item = {
        "name": artist,
        "id": "artist1",
    }
    album_item = {
        "name": "Album",
        "id": "album1",
    }
    return {
        "videoId": video_id,
        "videoType": video_type,
        "title": title,
        "artists": [artist_item],
        "album": album_item,
        "duration_seconds": duration,
    }


def build_track(video_id: str, title: str = "Next", length: str | None = "3:45", artist: str = "Bob",
                video_type: str = MUSIC_VIDEO_TYPE_ATV) -> dict[str, Any]:
    # A track of the watch playlist: the length comes as text, not as seconds
    track = build_result(video_id, title=title, artist=artist, video_type=video_type)
    del track["duration_seconds"]
    track["length"] = length
    return track


class TestYoutubeFinder(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        # The calls are spaced by a second in the app; the tests do not wait for it
        patcher = mock.patch("modules.youtube.songs.youtube_finder.SEARCH_INTERVAL_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    # region Helpers

    def build_wanted(self, duration: int | None = SAMPLE_DURATION, video_id: str | None = None) -> SongHint:
        # A song in memory, never saved
        external_ids = []
        if video_id is not None:
            external_ids.append(SongExternalId(provider=PROVIDER, key_type="id", external_id=video_id, source=None))
        return SongHint(
            title="STORED!",
            artists=["ada"],
            duration=duration,
            external_ids=external_ids,
        )

    async def create_seed(self, video_id: str | None = None) -> int:
        # A song of the library, with its video when it has one
        artist_id = await create_artist("ada")
        external_ids = []
        if video_id is not None:
            external_ids.append(make_external_id(PROVIDER, "id", video_id))
        return await create_song("STORED!", artist_id, None, None, external_ids)

    async def find_sources(self, music: FakeMusic, wanted: SongHint) -> list[FoundSource]:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).find_song_sources([wanted])

    async def list_suggestions(self, music: FakeMusic, seed_ids: list[int], limit: int = 10,
                               account: YoutubeAccount | None = None) -> list[SongHint]:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).suggest_songs(seed_ids, limit, account)

    def build_account(self) -> YoutubeAccount:
        work_dir = TEMP_DIR / "accounts" / self.id()
        return YoutubeAccount(1, {"cookies": ACCOUNT_COOKIES}, work_dir)

    def patch_account_clients(self, *clients: FakeMusic) -> mock.MagicMock:
        # YTMusic of the finder, built with the headers of an account: each build gives the next client
        factory = mock.patch.object(finder_module, "YTMusic", side_effect=list(clients))
        started = factory.start()
        self.addCleanup(factory.stop)
        return started

    def build_module(self, music: FakeMusic) -> YoutubeModule:
        module = YoutubeModule()
        module.name = MODULE_NAME
        module.music = music
        return module

    async def count_songs(self) -> int:
        async with session_factory() as session:
            return await session.scalar(select(func.count()).select_from(Song))

    def read_video_ids(self, hints: list[SongHint]) -> list[str]:
        video_ids = []
        for hint in hints:
            video_ids.append(hint.external_ids[0].external_id)
        return video_ids

    # endregion

    # region Finding

    async def test_the_results_of_the_search_are_found_songs_each_from_the_source_of_its_video(self) -> None:
        wanted = self.build_wanted()
        music = FakeMusic([build_result("video1"), build_result("video2", "Other")])

        found = await self.find_sources(music, wanted)

        self.assertEqual(music.calls, ["ada STORED!"])
        self.assertEqual(len(found), 2)
        self.assertIs(found[0].wanted, wanted)
        self.assertEqual(found[0].source, {
            "type": PROVIDER,
            "ref": {
                "video_id": "video1",
            },
        })
        self.assertEqual(found[0].hint.title, "Stored")
        self.assertEqual(found[0].hint.artists, ["Ada"])
        self.assertEqual(found[0].hint.album, "Album")
        self.assertEqual(found[0].hint.duration, SAMPLE_DURATION)
        self.assertEqual([(item.provider, item.key_type, item.external_id, item.source) for item in found[0].hint.external_ids],
                         [(PROVIDER, "id", "video1", MODULE_NAME)])
        self.assertEqual(found[1].hint.title, "Other")

    async def test_the_mark_of_a_variant_leaves_the_title_of_a_result(self) -> None:
        music = FakeMusic([build_result("video1", "Stored (Nightcore)")])

        found = await self.find_sources(music, self.build_wanted())

        self.assertEqual(found[0].hint.title, "Stored")
        self.assertEqual(found[0].hint.variant, "nightcore")

    async def test_a_result_that_is_not_the_audio_track_is_dropped(self) -> None:
        music = FakeMusic([build_result("video1", video_type="MUSIC_VIDEO_TYPE_OMV"), build_result("video2")])

        found = await self.find_sources(music, self.build_wanted())

        self.assertEqual(self.read_video_ids([item.hint for item in found]), ["video2"])

    async def test_a_wanted_song_with_its_youtube_id_is_that_video_without_a_search(self) -> None:
        wanted = self.build_wanted(video_id="known1")
        music = FakeMusic([build_result("video1")])

        found = await self.find_sources(music, wanted)

        self.assertEqual(music.calls, [])
        self.assertEqual(len(found), 1)
        self.assertIs(found[0].hint, wanted)
        self.assertEqual(found[0].source["ref"], {"video_id": "known1"})

    async def test_the_search_gives_at_most_the_found_limit_when_youtube_answers_more(self) -> None:
        results = []
        for number in range(FOUND_LIMIT + 5):
            results.append(build_result(f"video{number}"))
        music = FakeMusic(results)

        found = await self.find_sources(music, self.build_wanted())

        self.assertEqual(len(found), FOUND_LIMIT)

    async def test_finding_saves_nothing(self) -> None:
        await self.find_sources(FakeMusic([build_result("video1")]), self.build_wanted())

        self.assertEqual(await self.count_songs(), 0)

    # endregion

    # region Suggestions

    async def test_the_module_suggests_and_finds_songs(self) -> None:
        self.assertTrue(YoutubeModule().has_capability(ModuleCapability.SUGGEST))
        self.assertTrue(YoutubeModule().has_capability(ModuleCapability.FIND_SONG))

    async def test_the_suggestions_are_the_tracks_of_the_radio_of_the_seed_without_the_seed_in_their_order(self) -> None:
        music = FakeMusic([], [build_track("seed1"), build_track("next1", "One", "3:45"), build_track("next2", "Two", "1:02:03")])

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")], 10)

        self.assertEqual(music.watch_calls, [("seed1", True, 11)])
        self.assertEqual(music.calls, [])
        self.assertEqual([hint.title for hint in hints], ["One", "Two"])
        self.assertEqual([hint.duration for hint in hints], [225, 3723])
        self.assertEqual(self.read_video_ids(hints), ["next1", "next2"])
        self.assertEqual(hints[0].external_ids[0].provider, PROVIDER)
        self.assertEqual(hints[0].external_ids[0].key_type, "id")
        self.assertEqual(hints[0].artists, ["Bob"])
        self.assertEqual(hints[0].album, "Album")

    async def test_the_radios_of_several_seeds_come_in_turn_without_any_seed(self) -> None:
        tracks_by_video_id = {
            "seed1": [build_track("seed2"), build_track("a1", "A1"), build_track("a2", "A2")],
            "seed2": [build_track("b1", "B1")],
        }
        music = FakeMusic([], tracks_by_video_id=tracks_by_video_id)

        hints = await self.list_suggestions(music, [await self.create_seed("seed1"), await self.create_seed("seed2")])

        self.assertEqual([hint.title for hint in hints], ["A1", "B1", "A2"])

    async def test_a_seed_that_fails_is_logged_and_the_others_go_on(self) -> None:
        music = HalfFailingMusic([], [build_track("next1", "One")])

        with self.assertLogs(level="WARNING") as logs:
            hints = await self.list_suggestions(music, [await self.create_seed("broken"), await self.create_seed("seed1")])

        self.assertEqual([hint.title for hint in hints], ["One"])
        self.assertIn("YouTube Music failed after STORED!", logs.output[0])

    async def test_a_music_video_is_suggested_with_its_video_id_in_the_order_of_the_radio(self) -> None:
        music = FakeMusic([], [build_track("next1", "One", video_type="MUSIC_VIDEO_TYPE_OMV"), build_track("next2", "Two")])

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])

        self.assertEqual([hint.title for hint in hints], ["One", "Two"])
        self.assertEqual(self.read_video_ids(hints), ["next1", "next2"])
        self.assertEqual(music.watch_calls, [("seed1", True, 11)])

    async def test_a_seed_that_is_a_music_video_suggests_after_its_official_track(self) -> None:
        # The radio of a music video has only music videos
        tracks_by_video_id = {
            "seed1": [build_track("clip1", "One", video_type="MUSIC_VIDEO_TYPE_OMV")],
            "track1": [build_track("track1", "Stored"), build_track("next1", "One")],
        }
        music = FakeMusic([build_result("track1")], tracks_by_video_id=tracks_by_video_id)

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])

        self.assertEqual(music.calls, ["ada STORED!"])
        self.assertEqual(music.watch_calls, [("seed1", True, 11), ("track1", True, 11)])
        self.assertEqual(self.read_video_ids(hints), ["next1"])

    async def test_a_music_video_without_official_track_suggests_the_songs_of_its_music_videos(self) -> None:
        # As a song that was just downloaded and still has the title of its video
        music = FakeMusic([], [build_track("clip1", "One", video_type="MUSIC_VIDEO_TYPE_OMV")])

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])

        self.assertEqual([hint.title for hint in hints], ["One"])
        self.assertEqual(hints[0].duration, 225)
        self.assertEqual(self.read_video_ids(hints), ["clip1"])

    async def test_a_suggested_music_video_has_its_variant_apart_and_its_video_id(self) -> None:
        music = FakeMusic([], [build_track("clip1", "Nightcore - One", video_type="MUSIC_VIDEO_TYPE_UGC")])

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])

        self.assertEqual(hints[0].title, "One")
        self.assertEqual(hints[0].variant, "nightcore")
        self.assertEqual(self.read_video_ids(hints), ["clip1"])

    async def test_a_track_without_length_has_no_duration(self) -> None:
        music = FakeMusic([], [build_track("next1", length=None)])

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])

        self.assertIsNone(hints[0].duration)

    async def test_the_suggestions_are_cut_to_the_limit(self) -> None:
        tracks = []
        for number in range(5):
            tracks.append(build_track(f"next{number}", f"Title {number}"))
        music = FakeMusic([], tracks)

        hints = await self.list_suggestions(music, [await self.create_seed("seed1")], 2)

        self.assertEqual([hint.title for hint in hints], ["Title 0", "Title 1"])
        self.assertEqual(music.watch_calls, [("seed1", True, 3)])

    async def test_a_seed_without_video_id_is_looked_for_by_the_search(self) -> None:
        music = FakeMusic([build_result("video1")], [build_track("video1"), build_track("next1", "One")])

        hints = await self.list_suggestions(music, [await self.create_seed()])

        self.assertEqual(music.calls, ["ada STORED!"])
        self.assertEqual(music.watch_calls, [("video1", True, 11)])
        self.assertEqual([hint.title for hint in hints], ["One"])

    async def test_a_seed_that_is_not_found_has_no_suggestions_and_leaves_a_log_line(self) -> None:
        music = FakeMusic([build_result("video1", artist="Someone else")], [build_track("next1")])

        with self.assertLogs(level="INFO") as logs:
            hints = await self.list_suggestions(music, [await self.create_seed()])

        self.assertEqual(hints, [])
        self.assertEqual(music.watch_calls, [])
        self.assertIn("STORED! is not on YouTube Music", logs.output[0])

    async def test_nothing_is_saved_and_a_suggested_song_needs_no_search_to_be_found(self) -> None:
        music = FakeMusic([], [build_track("next1", "One")])
        hints = await self.list_suggestions(music, [await self.create_seed("seed1")])
        self.assertEqual(await self.count_songs(), 1)

        found = await self.find_sources(music, hints[0])

        self.assertEqual(music.calls, [])
        self.assertEqual(found[0].source["ref"], {"video_id": "next1"})
        self.assertEqual(await self.count_songs(), 1)

    # endregion

    # region Suggestions with an account

    async def test_with_an_account_the_radio_is_asked_to_a_client_built_for_the_call_with_its_headers(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        own = FakeMusic([], [build_track("next1", "Own")])
        factory = self.patch_account_clients(own)

        hints = await self.list_suggestions(shared, [await self.create_seed("seed1")], 10, self.build_account())

        self.assertEqual([hint.title for hint in hints], ["Own"])
        self.assertEqual(own.watch_calls, [("seed1", True, 11)])
        self.assertEqual(shared.watch_calls, [])
        headers = factory.call_args.args[0]
        self.assertIn(f"SID={SECRET}", headers["cookie"])
        self.assertRegex(headers["authorization"], r"^SAPISIDHASH \d+_[0-9a-f]{40}$")

    async def test_each_call_with_an_account_builds_its_own_client(self) -> None:
        shared = FakeMusic([], [build_track("next1")])
        first = FakeMusic([], [build_track("next1")])
        second = FakeMusic([], [build_track("next1")])
        factory = self.patch_account_clients(first, second)
        seed_id = await self.create_seed("seed1")

        await self.list_suggestions(shared, [seed_id], 10, self.build_account())
        await self.list_suggestions(shared, [seed_id], 10, self.build_account())

        self.assertEqual(factory.call_count, 2)
        self.assertEqual(len(first.watch_calls), 1)
        self.assertEqual(len(second.watch_calls), 1)
        self.assertEqual(shared.watch_calls, [])

    async def test_without_an_account_the_shared_client_is_used_and_no_other_is_built(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        factory = self.patch_account_clients()

        hints = await self.list_suggestions(shared, [await self.create_seed("seed1")])

        self.assertEqual([hint.title for hint in hints], ["Shared"])
        factory.assert_not_called()

    async def test_an_answer_that_says_the_session_is_signed_out_is_an_expired_account_without_secrets(self) -> None:
        self.patch_account_clients(FailingMusic(YTMusicServerError(SIGNED_OUT_ERROR)))
        seed_id = await self.create_seed("seed1")

        with self.assertNoLogs():
            with self.assertRaises(AccountExpiredError) as raised:
                await self.list_suggestions(FakeMusic([]), [seed_id], 10, self.build_account())

        self.assertIn("signed out", str(raised.exception))
        self.assertNotIn(SECRET, repr(raised.exception))
        self.assertNotIn(SAPISID, repr(raised.exception))
        self.assertIsNone(raised.exception.__cause__)

    async def test_any_other_failure_of_the_service_is_not_an_expired_account(self) -> None:
        failure = YTMusicServerError("Server returned HTTP 500: Internal Server Error.\nTry later")
        self.patch_account_clients(FailingMusic(failure))
        seed_id = await self.create_seed("seed1")

        with self.assertLogs(level="WARNING"):
            with self.assertRaisesRegex(RuntimeError, "Every suggestion failed: Server returned HTTP 500"):
                await self.list_suggestions(FakeMusic([]), [seed_id], 10, self.build_account())

    async def test_the_module_suggests_with_the_account_of_the_call_and_leaves_its_shared_client_without_it(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        own = FakeMusic([], [build_track("next1", "Own")])
        self.patch_account_clients(own)
        module = self.build_module(shared)
        seed_id = await self.create_seed("seed1")

        async with session_factory() as session:
            context = ModuleContext(session, {}, {"youtube": self.build_account()}, None)
            hints = await module.suggest_songs([seed_id], 10, context)

        self.assertEqual([hint.title for hint in hints], ["Own"])
        self.assertEqual(shared.watch_calls, [])
        self.assertIs(module.music, shared)

    async def test_the_module_suggests_with_its_shared_client_when_the_call_has_no_account(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        factory = self.patch_account_clients()
        module = self.build_module(shared)
        seed_id = await self.create_seed("seed1")

        async with session_factory() as session:
            context = ModuleContext(session, {}, {"youtube": None}, None)
            hints = await module.suggest_songs([seed_id], 10, context)

        self.assertEqual([hint.title for hint in hints], ["Shared"])
        factory.assert_not_called()

    # endregion


if __name__ == "__main__":
    unittest.main()
