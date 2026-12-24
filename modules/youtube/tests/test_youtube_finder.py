from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from datetime import datetime
from typing import Any
from unittest import mock

from sqlalchemy import select
from ytmusicapi.exceptions import YTMusicServerError

from ov_radio.database import session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.services.crud.song_service import SongService
from ov_radio.testing.catalog_samples import SAMPLE_DURATION, create_artist, create_song, make_external_id
from ov_radio.testing.database_test_case import DatabaseTestCase

from ..accounts.youtube_account import YoutubeAccount
from ..songs import youtube_finder as finder_module
from ..songs.youtube_finder import FOUND_LIMIT, MUSIC_VIDEO_TYPE_ATV, YoutubeFinder
from ..youtube_module import YoutubeModule

MODULE_NAME = "youtube"
PROVIDER = "youtube.com"
EXPIRES_AT = datetime(2030, 1, 1, 12, 0, 0)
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

    def build_wanted(self, duration: int | None = SAMPLE_DURATION, video_id: str | None = None) -> Song:
        # A temporary song, never saved: the artist is a name in its hint
        hint = {
            "artists": ["ada"],
        }
        external_ids = []
        if video_id is not None:
            external_ids.append(SongExternalId(provider=PROVIDER, key_type="id", external_id=video_id))
        return Song(
            title="STORED!",
            duration=duration,
            info_hint=hint,
            external_ids=external_ids,
        )

    async def create_library_song(self, video_id: str) -> int:
        artist_id = await create_artist("Ada")
        external_ids = [make_external_id(PROVIDER, "id", video_id)]
        return await create_song("Stored", artist_id, None, None, external_ids)

    async def find(self, music: FakeMusic, wanted: Song) -> Song | None:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).find_song(wanted, EXPIRES_AT)

    async def list_found(self, music: FakeMusic, wanted: Song) -> list[Song]:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).list_found_songs(wanted)

    async def add(self, music: FakeMusic, found: Song) -> Song:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).add_found_song(found)

    async def list_suggestions(self, music: FakeMusic, seed: Song, limit: int = 10,
                               account: YoutubeAccount | None = None) -> list[Song]:
        async with session_factory() as session:
            return await YoutubeFinder(music, session, MODULE_NAME).suggest_songs(seed, limit, account)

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

    async def read_songs(self) -> list[Song]:
        async with session_factory() as session:
            ids = list(await session.scalars(select(Song.id).order_by(Song.id)))
            return await SongService(session).find_by_ids(ids)

    # endregion

    async def test_the_title_artist_and_duration_find_it_and_save_it_requested_with_expiry(self) -> None:
        music = FakeMusic([build_result("other", title="Other"), build_result("video1")])

        found = await self.find(music, self.build_wanted())

        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertEqual(found.id, songs[0].id)
        self.assertEqual(songs[0].title, "Stored")
        self.assertEqual(songs[0].file_status, FileStatus.REQUESTED)
        self.assertEqual(songs[0].expires_at, EXPIRES_AT)
        self.assertEqual(songs[0].duration, SAMPLE_DURATION)
        self.assertEqual(songs[0].info_hint, {
            "title": "Stored",
            "artists": ["Ada"],
            "album": "Album",
        })
        self.assertEqual(len(songs[0].external_ids), 1)
        self.assertEqual(songs[0].external_ids[0].provider, PROVIDER)
        self.assertEqual(songs[0].external_ids[0].key_type, "id")
        self.assertEqual(songs[0].external_ids[0].external_id, "video1")
        self.assertEqual(music.calls, ["ada STORED!"])

    async def test_a_duration_that_differs_by_five_seconds_still_finds_it(self) -> None:
        music = FakeMusic([build_result("video1", duration=SAMPLE_DURATION + 5)])

        self.assertIsNotNone(await self.find(music, self.build_wanted()))

    async def test_a_duration_that_differs_by_six_seconds_does_not_find_it(self) -> None:
        music = FakeMusic([build_result("video1", duration=SAMPLE_DURATION + 6)])

        self.assertIsNone(await self.find(music, self.build_wanted()))
        self.assertEqual(await self.read_songs(), [])

    async def test_a_wanted_song_without_duration_does_not_find_it(self) -> None:
        music = FakeMusic([build_result("video1")])

        self.assertIsNone(await self.find(music, self.build_wanted(None)))
        self.assertEqual(await self.read_songs(), [])

    async def test_another_artist_does_not_find_it(self) -> None:
        music = FakeMusic([build_result("video1", artist="Someone else")])

        self.assertIsNone(await self.find(music, self.build_wanted()))

    async def test_a_result_that_is_not_the_audio_track_is_dropped(self) -> None:
        music = FakeMusic([build_result("video1", video_type="MUSIC_VIDEO_TYPE_OMV")])

        self.assertIsNone(await self.find(music, self.build_wanted()))
        self.assertEqual(await self.list_found(music, self.build_wanted()), [])

    async def test_a_wanted_song_with_its_youtube_id_is_that_video_without_a_search(self) -> None:
        music = FakeMusic([])

        found = await self.find(music, self.build_wanted(video_id="video9"))

        self.assertEqual(music.calls, [])
        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertEqual(found.id, songs[0].id)
        self.assertEqual(songs[0].file_status, FileStatus.REQUESTED)
        self.assertEqual(songs[0].external_ids[0].external_id, "video9")

    async def test_a_video_the_library_has_comes_back_as_it_is_and_nothing_is_saved(self) -> None:
        library_id = await self.create_library_song("video1")
        music = FakeMusic([build_result("video1")])

        found = await self.find(music, self.build_wanted())

        self.assertEqual(found.id, library_id)
        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0].file_status, FileStatus.PLACED)
        self.assertIsNone(songs[0].expires_at)

    async def test_the_list_gives_new_songs_not_saved_and_the_library_song_in_place(self) -> None:
        library_id = await self.create_library_song("video1")
        music = FakeMusic([build_result("video1"), build_result("video2", title="Second", duration=100)])

        songs = await self.list_found(music, self.build_wanted(None))

        self.assertEqual(len(songs), 2)
        self.assertEqual(songs[0].id, library_id)
        self.assertIsNone(songs[1].id)
        self.assertEqual(songs[1].title, "Second")
        self.assertEqual(songs[1].duration, 100)
        self.assertEqual(songs[1].external_ids[0].external_id, "video2")
        self.assertEqual(songs[1].info_hint, {
            "title": "Second",
            "artists": ["Ada"],
            "album": "Album",
        })
        self.assertEqual(len(await self.read_songs()), 1)

    async def test_adding_a_new_song_saves_it_requested_without_expiry(self) -> None:
        music = FakeMusic([build_result("video2", title="Second")])
        listed = await self.list_found(music, self.build_wanted(None))

        added = await self.add(music, listed[0])

        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertEqual(added.id, songs[0].id)
        self.assertEqual(songs[0].title, "Second")
        self.assertEqual(songs[0].file_status, FileStatus.REQUESTED)
        self.assertIsNone(songs[0].expires_at)
        self.assertEqual(songs[0].external_ids[0].external_id, "video2")

    async def test_adding_a_song_of_the_library_returns_it_as_it_is(self) -> None:
        library_id = await self.create_library_song("video1")
        music = FakeMusic([build_result("video1")])
        listed = await self.list_found(music, self.build_wanted(None))

        added = await self.add(music, listed[0])

        self.assertEqual(added.id, library_id)
        self.assertEqual(len(await self.read_songs()), 1)

    async def test_adding_a_new_song_whose_video_the_library_has_returns_the_library_song(self) -> None:
        # The list was made before another flow saved the video
        music = FakeMusic([build_result("video1")])
        listed = await self.list_found(music, self.build_wanted(None))
        library_id = await self.create_library_song("video1")

        added = await self.add(music, listed[0])

        self.assertEqual(added.id, library_id)
        self.assertEqual(len(await self.read_songs()), 1)

    # region Songs in the trash

    async def trash_library_song(self, video_id: str) -> int:
        library_id = await self.create_library_song(video_id)
        async with session_factory() as session:
            await SongService(session).delete([library_id], trash=True)
        return library_id

    async def test_a_video_whose_song_is_in_the_trash_is_never_found_again(self) -> None:
        await self.trash_library_song("video1")
        music = FakeMusic([build_result("video1")])

        self.assertIsNone(await self.find(music, self.build_wanted()))
        self.assertIsNone(await self.find(FakeMusic([]), self.build_wanted(video_id="video1")))

        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertIsNotNone(songs[0].deleted_at)

    async def test_the_list_gives_the_song_in_the_trash_in_its_place(self) -> None:
        trashed_id = await self.trash_library_song("video1")
        music = FakeMusic([build_result("video2", title="Second", duration=100), build_result("video1")])

        songs = await self.list_found(music, self.build_wanted(None))

        self.assertEqual(len(songs), 2)
        self.assertIsNone(songs[0].id)
        self.assertEqual(songs[1].id, trashed_id)
        self.assertIsNotNone(songs[1].deleted_at)
        self.assertEqual(len(await self.read_songs()), 1)

    async def test_adding_a_song_in_the_trash_restores_it_requested_without_expiry(self) -> None:
        trashed_id = await self.trash_library_song("video1")
        async with session_factory() as session:
            await SongService(session).save([{"id": trashed_id, "expires_at": EXPIRES_AT}])
        music = FakeMusic([build_result("video1")])
        listed = await self.list_found(music, self.build_wanted(None))

        added = await self.add(music, listed[0])

        self.assertEqual(added.id, trashed_id)
        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertIsNone(songs[0].deleted_at)
        self.assertIsNone(songs[0].expires_at)
        self.assertEqual(songs[0].file_status, FileStatus.REQUESTED)

    async def test_adding_a_new_song_whose_video_is_in_the_trash_restores_that_song(self) -> None:
        # The list was made before the song went to the trash
        music = FakeMusic([build_result("video1")])
        listed = await self.list_found(music, self.build_wanted(None))
        trashed_id = await self.trash_library_song("video1")

        added = await self.add(music, listed[0])

        self.assertEqual(added.id, trashed_id)
        songs = await self.read_songs()
        self.assertEqual(len(songs), 1)
        self.assertIsNone(songs[0].deleted_at)
        self.assertEqual(songs[0].file_status, FileStatus.REQUESTED)

    # endregion

    async def test_the_list_has_at_most_the_found_limit_when_the_search_answers_more(self) -> None:
        # YTMusic.search takes its limit as a minimum: a search of 10 answers 20
        results = []
        for number in range(2 * FOUND_LIMIT):
            results.append(build_result(f"video{number}", title=f"Title {number}", duration=100))
        music = FakeMusic(results)

        songs = await self.list_found(music, self.build_wanted(None))

        self.assertEqual(len(songs), FOUND_LIMIT)
        self.assertEqual(songs[0].external_ids[0].external_id, "video0")

    async def test_the_automatic_search_looks_at_all_the_results(self) -> None:
        results = []
        for number in range(2 * FOUND_LIMIT):
            results.append(build_result(f"video{number}", title=f"Title {number}", duration=100))
        results.append(build_result("last"))
        music = FakeMusic(results)

        found = await self.find(music, self.build_wanted())

        songs = await self.read_songs()
        self.assertEqual(found.id, songs[0].id)
        self.assertEqual(songs[0].external_ids[0].external_id, "last")

    # region Suggestions

    async def test_the_module_suggests(self) -> None:
        self.assertTrue(YoutubeModule().has_capability(ModuleCapability.SUGGEST))

    async def test_the_suggestions_are_the_tracks_of_the_radio_of_the_seed_without_the_seed_in_their_order(self) -> None:
        music = FakeMusic([], [build_track("seed1"), build_track("next1", "One", "3:45"), build_track("next2", "Two", "1:02:03")])

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"), 10)

        self.assertEqual(music.watch_calls, [("seed1", True, 11)])
        self.assertEqual(music.calls, [])
        self.assertEqual([song.title for song in songs], ["One", "Two"])
        self.assertEqual([song.duration for song in songs], [225, 3723])
        self.assertEqual([song.external_ids[0].external_id for song in songs], ["next1", "next2"])
        self.assertEqual(songs[0].external_ids[0].provider, PROVIDER)
        self.assertEqual(songs[0].external_ids[0].key_type, "id")
        self.assertEqual(songs[0].info_hint, {
            "title": "One",
            "artists": ["Bob"],
            "album": "Album",
        })

    async def test_a_music_video_is_suggested_with_its_video_id_in_the_order_of_the_radio(self) -> None:
        music = FakeMusic([], [build_track("next1", "One", video_type="MUSIC_VIDEO_TYPE_OMV"), build_track("next2", "Two")])

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))

        self.assertEqual([song.title for song in songs], ["One", "Two"])
        self.assertEqual([song.external_ids[0].external_id for song in songs], ["next1", "next2"])
        self.assertEqual(music.watch_calls, [("seed1", True, 11)])

    async def test_a_seed_that_is_a_music_video_suggests_after_its_official_track(self) -> None:
        # The radio of a music video has only music videos
        tracks_by_video_id = {
            "seed1": [build_track("clip1", "One", video_type="MUSIC_VIDEO_TYPE_OMV")],
            "track1": [build_track("track1", "Stored"), build_track("next1", "One")],
        }
        music = FakeMusic([build_result("track1")], tracks_by_video_id=tracks_by_video_id)

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))

        self.assertEqual(music.calls, ["ada STORED!"])
        self.assertEqual(music.watch_calls, [("seed1", True, 11), ("track1", True, 11)])
        self.assertEqual([song.external_ids[0].external_id for song in songs], ["next1"])

    async def test_a_music_video_without_official_track_suggests_the_songs_of_its_music_videos(self) -> None:
        # As a song that was just downloaded and still has the title of its video
        music = FakeMusic([], [build_track("clip1", "One", video_type="MUSIC_VIDEO_TYPE_OMV")])

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))

        self.assertEqual([song.title for song in songs], ["One"])
        self.assertEqual(songs[0].duration, 225)
        self.assertEqual(songs[0].external_ids[0].external_id, "clip1")

    async def test_a_suggested_music_video_is_found_by_its_video_id_without_a_search(self) -> None:
        music = FakeMusic([], [build_track("clip1", "Nightcore - One", video_type="MUSIC_VIDEO_TYPE_UGC")])
        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))
        music.calls.clear()

        found = await self.find(music, songs[0])

        self.assertEqual(music.calls, [])
        self.assertEqual(found.title, "Nightcore - One")
        self.assertEqual(found.file_status, FileStatus.REQUESTED)
        saved = await self.read_songs()
        self.assertEqual(saved[0].external_ids[0].external_id, "clip1")

    async def test_a_track_without_length_has_no_duration(self) -> None:
        music = FakeMusic([], [build_track("next1", length=None)])

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))

        self.assertIsNone(songs[0].duration)

    async def test_the_suggestions_are_cut_to_the_limit(self) -> None:
        tracks = []
        for number in range(5):
            tracks.append(build_track(f"next{number}", f"Title {number}"))
        music = FakeMusic([], tracks)

        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"), 2)

        self.assertEqual([song.title for song in songs], ["Title 0", "Title 1"])
        self.assertEqual(music.watch_calls, [("seed1", True, 3)])

    async def test_a_seed_without_video_id_is_looked_for_as_a_wanted_song_is(self) -> None:
        music = FakeMusic([build_result("video1")], [build_track("video1"), build_track("next1", "One")])

        songs = await self.list_suggestions(music, self.build_wanted())

        self.assertEqual(music.calls, ["ada STORED!"])
        self.assertEqual(music.watch_calls, [("video1", True, 11)])
        self.assertEqual([song.title for song in songs], ["One"])

    async def test_a_seed_that_is_not_found_has_no_suggestions_and_leaves_a_log_line(self) -> None:
        music = FakeMusic([build_result("video1", artist="Someone else")], [build_track("next1")])

        with self.assertLogs(level="INFO") as logs:
            songs = await self.list_suggestions(music, self.build_wanted())

        self.assertEqual(songs, [])
        self.assertEqual(music.watch_calls, [])
        self.assertIn("STORED! is not on YouTube Music", logs.output[0])

    async def test_nothing_is_saved_and_a_suggested_song_needs_no_search_to_be_found(self) -> None:
        music = FakeMusic([], [build_track("next1", "One")])
        songs = await self.list_suggestions(music, self.build_wanted(video_id="seed1"))
        self.assertEqual(await self.read_songs(), [])

        found = await self.find(music, songs[0])

        self.assertEqual(music.calls, [])
        saved = await self.read_songs()
        self.assertEqual(len(saved), 1)
        self.assertEqual(found.id, saved[0].id)
        self.assertEqual(saved[0].title, "One")
        self.assertEqual(saved[0].file_status, FileStatus.REQUESTED)
        self.assertEqual(saved[0].expires_at, EXPIRES_AT)
        self.assertEqual(saved[0].external_ids[0].external_id, "next1")

    # endregion

    # region Suggestions with an account

    async def test_with_an_account_the_radio_is_asked_to_a_client_built_for_the_call_with_its_headers(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        own = FakeMusic([], [build_track("next1", "Own")])
        factory = self.patch_account_clients(own)

        songs = await self.list_suggestions(shared, self.build_wanted(video_id="seed1"), 10, self.build_account())

        self.assertEqual([song.title for song in songs], ["Own"])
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

        await self.list_suggestions(shared, self.build_wanted(video_id="seed1"), 10, self.build_account())
        await self.list_suggestions(shared, self.build_wanted(video_id="seed1"), 10, self.build_account())

        self.assertEqual(factory.call_count, 2)
        self.assertEqual(len(first.watch_calls), 1)
        self.assertEqual(len(second.watch_calls), 1)
        self.assertEqual(shared.watch_calls, [])

    async def test_without_an_account_the_shared_client_is_used_and_no_other_is_built(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        factory = self.patch_account_clients()

        songs = await self.list_suggestions(shared, self.build_wanted(video_id="seed1"))

        self.assertEqual([song.title for song in songs], ["Shared"])
        factory.assert_not_called()

    async def test_an_answer_that_says_the_session_is_signed_out_is_an_expired_account_without_secrets(self) -> None:
        self.patch_account_clients(FailingMusic(YTMusicServerError(SIGNED_OUT_ERROR)))

        with self.assertNoLogs():
            with self.assertRaises(AccountExpiredError) as raised:
                await self.list_suggestions(FakeMusic([]), self.build_wanted(video_id="seed1"), 10, self.build_account())

        self.assertIn("signed out", str(raised.exception))
        self.assertNotIn(SECRET, repr(raised.exception))
        self.assertNotIn(SAPISID, repr(raised.exception))
        self.assertIsNone(raised.exception.__cause__)

    async def test_any_other_failure_of_the_service_is_not_an_expired_account(self) -> None:
        failure = YTMusicServerError("Server returned HTTP 500: Internal Server Error.\nTry later")
        self.patch_account_clients(FailingMusic(failure))

        with self.assertRaises(YTMusicServerError):
            await self.list_suggestions(FakeMusic([]), self.build_wanted(video_id="seed1"), 10, self.build_account())

    async def test_the_module_suggests_with_the_account_of_the_call_and_leaves_its_shared_client_without_it(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        own = FakeMusic([], [build_track("next1", "Own")])
        self.patch_account_clients(own)
        module = self.build_module(shared)

        async with session_factory() as session:
            call = ModuleCall(session, {}, {"youtube": self.build_account()})
            songs = await module.suggest_songs(self.build_wanted(video_id="seed1"), 10, call)

        self.assertEqual([song.title for song in songs], ["Own"])
        self.assertEqual(shared.watch_calls, [])
        self.assertIs(module.music, shared)

    async def test_the_module_suggests_with_its_shared_client_when_the_call_has_no_account(self) -> None:
        shared = FakeMusic([], [build_track("next1", "Shared")])
        factory = self.patch_account_clients()
        module = self.build_module(shared)

        async with session_factory() as session:
            call = ModuleCall(session, {}, {"youtube": None})
            songs = await module.suggest_songs(self.build_wanted(video_id="seed1"), 10, call)

        self.assertEqual([song.title for song in songs], ["Shared"])
        factory.assert_not_called()

    # endregion


if __name__ == "__main__":
    unittest.main()
