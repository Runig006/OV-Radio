import ov_radio.testing.test_environment  # noqa: F401

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.ingest.download_controller import DownloadController
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import (
    create_song,
    find_song,
    make_external_id,
    make_source_form,
    save_song_values,
)
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

FAKE_NAME = "fakesource"
FAKE_TYPE = "fakesource.test"

# How far from the expected time an expiry may be, since the test and the flow do not run at the same instant
TOLERANCE = timedelta(minutes=5)


def build_change(kind: str, saved: list[int]) -> dict[str, Any]:
    # The message of the WS hub that tells the front which rows of a kind changed
    return {
        "kind": kind,
        "saved": saved,
        "deleted": [],
    }


class FakeSourceModule(Module):
    # A source of its type lists the keys of its ref: each one is a song with that external id, saved the first time it
    # is seen. With fail_after the listing raises after that many songs
    def __init__(self) -> None:
        self.fail_after: int | None = None

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(FAKE_TYPE)]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        if "keys" not in ref:
            raise InvalidRefError("The ref has no keys")

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        return self.iterate_songs(source, origin, call.session)

    async def iterate_songs(self, source: dict[str, Any], origin: int,
                            session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        yielded_count = 0
        for key in source["ref"]["keys"]:
            if self.fail_after is not None and yielded_count >= self.fail_after:
                raise RuntimeError("The site went down")
            song_service = SongService(session)
            songs = await song_service.find_songs_by_external_ids(FAKE_TYPE, "id", [key])
            if not songs:
                item = {
                    "title": "Song " + key,
                    "origin": origin,
                    "file_status": FileStatus.PENDING,
                    "info_status": InfoStatus.PENDING,
                    "external_ids": [make_external_id(FAKE_TYPE, "id", key)],
                }
                songs = await song_service.save([item])
            yielded_count += 1
            yield songs[0], True


class MergingMetaModule(Module):
    # Merges every song it gets into the kept one, as MusicBrainz does with two songs of the same recording
    def __init__(self, kept_id: int) -> None:
        self.kept_id = kept_id

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        await SongService(context.session).merge(self.kept_id, song_ids)
        merged = {}
        for song_id in song_ids:
            merged[song_id] = self.kept_id
        return ProcessedSongs(failed={}, merged=merged)


class DeletingMetaModule(Module):
    # Deletes for good the song of that title while meta runs, as the user may meanwhile
    def __init__(self, title: str) -> None:
        self.title = title

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        song_service = SongService(context.session)
        for song in await song_service.find_by_ids(song_ids):
            if song.title == self.title:
                await song_service.delete([song.id], trash=False)
        return ProcessedSongs(failed={}, merged={})


class TestRadioExpiry(DatabaseTestCase):
    # A song is permanent only when it was added on purpose. What reaches the app through a radio source is temporary
    # when it is new; a playlist, or the action that makes it permanent, removes the clock

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeSourceModule()
        loaded = self.add_module(FAKE_NAME, self.module)
        await get_module_registry().start_module(loaded)
        await self.register_settings()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id
        self.radio_id = await self.save_radio()
        self.queue = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, self.queue)

    # region Helpers

    def build_caller(self) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value, Permission.PLAYLISTS_CREATE.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    async def save_radio(self) -> int:
        editor = {
            "user_id": self.user_id,
            "can_edit": True,
        }
        item = {
            "name": "Mix",
            "users": [editor],
        }
        async with session_factory() as session:
            radios = await RadioService(session).save([item])
        return radios[0].id

    async def add_radio_source(self, keys: list[str]) -> int:
        # The work the route of the radio queues for the source
        async with session_factory() as session:
            answer = await RadioController().add_source(radio_id=self.radio_id, type=FAKE_TYPE, ref={"keys": keys},
                                                        session=session, user=self.build_caller())
        self.assertEqual(answer, {"queued": True})
        async with session_factory() as session:
            works = await WorkService(session).find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, [self.radio_id])
        return works[0].id

    async def find_work(self, work_id: int) -> Work:
        async with session_factory() as session:
            return (await WorkService(session).find_by_ids([work_id]))[0]

    async def start_meta_module(self, module: Module) -> None:
        await get_module_registry().start_module(self.add_module("fakemeta", module))

    async def list_queue(self) -> list[tuple[str, int]]:
        # Each entry as the title of its song and its origin
        async with session_factory() as session:
            rows, next_cursor, total = await RadioService(session).list_songs(self.radio_id, None, 100)
        entries = []
        for song, origin in rows:
            entries.append((song.title, origin))
        return entries

    async def find_song_by_title(self, title: str) -> Song:
        async with session_factory() as session:
            return await session.scalar(select(Song).where(Song.title == title))

    async def make_temporary(self, song_id: int, hours: float) -> None:
        await save_song_values(song_id, {"expires_at": utc_now() + timedelta(hours=hours)})

    def drain_messages(self) -> list[dict[str, Any]]:
        messages = []
        while not self.queue.empty():
            messages.append(self.queue.get_nowait())
        return messages

    async def save_playlist(self, sources: list[dict[str, Any]]) -> int:
        editor = {
            "user_id": self.user_id,
            "can_edit": True,
        }
        item = {
            "users": [editor],
            "name": "Playlist",
            "public": False,
            "sources": sources,
        }
        async with session_factory() as session:
            saved = await PlaylistController().save_models(items=[item], session=session, user=self.build_caller())
        return saved[0]["id"]

    # endregion

    # region Source of a radio

    async def test_a_source_fills_the_queue_when_its_import_ends_and_a_retry_loses_and_repeats_nothing(self) -> None:
        work_id = await self.add_radio_source(["a", "b", "c", "d"])
        self.module.fail_after = 2

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.run_due_works()

        # The download waits for its retry, keeping the two songs it downloaded; nothing is in the queue yet
        self.assertEqual(await self.list_queue(), [])
        async with session_factory() as session:
            downloads = await WorkService(session).find_waiting_works([WorkType.DOWNLOAD], [], 10)
        self.assertEqual(downloads[0].attempts, 1)
        self.assertEqual(len(downloads[0].payload["result"]["downloaded_ids"]), 2)
        self.assertIsNone((await self.find_work(work_id)).run_at)

        self.module.fail_after = None
        async with session_factory() as session:
            item = {
                "id": downloads[0].id,
                "run_at": utc_now(),
            }
            await WorkService(session).save([item])
        await self.run_due_works()

        titles = []
        for title, origin in await self.list_queue():
            titles.append(title)
            self.assertEqual(origin, RadioSongOrigin.SOURCE)
        self.assertEqual(titles, ["Song a", "Song b", "Song c", "Song d"])
        download = await self.find_work(downloads[0].id)
        self.assertEqual(len(download.result["downloaded_ids"]), 4)
        loaded = await self.find_work(work_id)
        self.assertEqual(len(loaded.result["song_ids"]), 4)

    async def test_a_source_goes_to_the_end_of_what_the_queue_has(self) -> None:
        by_hand_id = await create_song("By hand")
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [by_hand_id], RadioSongOrigin.HAND)
        await self.add_radio_source(["a"])

        await self.run_due_works()

        expected_queue = [("By hand", RadioSongOrigin.HAND), ("Song a", RadioSongOrigin.SOURCE)]
        self.assertEqual(await self.list_queue(), expected_queue)

    async def test_the_new_songs_of_a_source_are_temporary_for_the_hours_of_the_setting(self) -> None:
        await self.save_setting("radios.song_hours", 2)
        await self.add_radio_source(["a", "b"])

        await self.run_due_works()

        for title in ("Song a", "Song b"):
            song = await self.find_song_by_title(title)
            self.assertLess(abs(song.expires_at - (utc_now() + timedelta(hours=2))), TOLERANCE)

    async def test_a_song_that_was_permanent_is_never_given_an_expiry(self) -> None:
        old_id = await create_song("Old", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        await self.add_radio_source(["a"])

        await self.run_due_works()

        self.assertEqual(await self.list_queue(), [("Old", RadioSongOrigin.SOURCE)])
        self.assertIsNone((await find_song(old_id)).expires_at)

    async def test_a_temporary_song_that_is_used_again_gets_its_clock_extended(self) -> None:
        old_id = await create_song("Old", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        await self.make_temporary(old_id, 1)
        await self.add_radio_source(["a"])

        await self.run_due_works()

        expires_at = (await find_song(old_id)).expires_at
        self.assertLess(abs(expires_at - (utc_now() + timedelta(hours=24))), TOLERANCE)

    async def test_a_new_song_that_a_playlist_has_stays_permanent(self) -> None:
        await self.add_radio_source(["a", "b"])
        # Created after the work was queued, and a playlist holds it
        song_a_id = await create_song("Song a", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        playlist_id = await self.save_playlist([])
        async with session_factory() as session:
            await PlaylistService(session).add_songs(playlist_id, [song_a_id])

        await self.run_due_works()

        self.assertIsNone((await find_song(song_a_id)).expires_at)
        self.assertIsNotNone((await self.find_song_by_title("Song b")).expires_at)
        self.assertEqual(len(await self.list_queue()), 2)

    async def test_a_song_meta_merged_goes_into_the_queue_as_the_song_it_became(self) -> None:
        kept_id = await create_song("Kept")
        await self.start_meta_module(MergingMetaModule(kept_id))
        await self.add_radio_source(["a"])

        await self.run_due_works()

        self.assertEqual(await self.list_queue(), [("Kept", RadioSongOrigin.SOURCE)])

    async def test_a_song_deleted_for_good_meanwhile_is_left_out_and_the_rest_go_on(self) -> None:
        await self.start_meta_module(DeletingMetaModule("Song a"))
        await self.add_radio_source(["a", "b"])

        await self.run_due_works()

        self.assertEqual(await self.list_queue(), [("Song b", RadioSongOrigin.SOURCE)])

    async def test_the_radio_is_announced_when_its_work_is_queued_and_when_it_ends(self) -> None:
        self.drain_messages()
        work_id = await self.add_radio_source([])
        self.assertIn(build_change("radios", [self.radio_id]), self.drain_messages())

        # Its first step waits for the import and announces that; what comes after is the end
        await get_download_worker().run_work(work_id)
        self.drain_messages()
        await self.run_due_works()

        self.assertIn(build_change("radios", [self.radio_id]), self.drain_messages())
        async with session_factory() as session:
            open_works = await WorkService(session).find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, [self.radio_id])
        self.assertEqual(open_works, [])

    async def test_a_radio_that_is_gone_leaves_the_songs_it_was_to_bring_without_an_expiry(self) -> None:
        song_id = await create_song("Fresh")

        async with session_factory() as session:
            with self.assertRaises(NotFoundError):
                await RadioService(session).add_songs(self.radio_id + 100, [song_id], RadioSongOrigin.SOURCE,
                                                      utc_now() - timedelta(hours=1))

        self.assertIsNone((await self.find_song_by_title("Fresh")).expires_at)

    async def test_the_same_source_of_a_radio_is_queued_once_and_a_single_download_is_another_work(self) -> None:
        await self.add_radio_source(["a"])

        async with session_factory() as session:
            answer = await RadioController().add_source(radio_id=self.radio_id, type=FAKE_TYPE, ref={"keys": ["a"]},
                                                        session=session, user=self.build_caller())
        self.assertEqual(answer, {"queued": False})
        answer = await DownloadController().queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None,
                                                          user=self.build_caller())
        self.assertEqual(answer, {"queued": True})

    async def test_a_ref_its_module_refuses_is_not_queued(self) -> None:
        async with session_factory() as session:
            with self.assertRaisesRegex(InvalidRefError, "The ref has no keys"):
                await RadioController().add_source(radio_id=self.radio_id, type=FAKE_TYPE, ref={}, session=session,
                                                   user=self.build_caller())
            works = await WorkService(session).find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, [self.radio_id])
        self.assertEqual(works, [])

    # endregion

    # region Playlists

    async def test_a_temporary_song_that_enters_a_playlist_by_add_songs_loses_its_expiry_and_is_announced(self) -> None:
        song_id = await create_song("Temporary")
        permanent_id = await create_song("Permanent")
        await self.make_temporary(song_id, 3)
        playlist_id = await self.save_playlist([])
        self.drain_messages()

        async with session_factory() as session:
            await PlaylistService(session).add_songs(playlist_id, [song_id, permanent_id])

        self.assertIsNone((await find_song(song_id)).expires_at)
        self.assertIsNone((await find_song(permanent_id)).expires_at)
        messages = self.drain_messages()
        self.assertIn(build_change("songs", [song_id]), messages)
        self.assertIn(build_change("playlists", [playlist_id]), messages)

    async def test_a_playlist_that_has_only_permanent_songs_announces_no_song(self) -> None:
        song_id = await create_song("Permanent")
        playlist_id = await self.save_playlist([])
        self.drain_messages()

        async with session_factory() as session:
            await PlaylistService(session).add_songs(playlist_id, [song_id])

        for message in self.drain_messages():
            self.assertNotEqual(message["kind"], "songs")

    async def test_a_temporary_song_that_enters_a_playlist_by_a_save_with_songs_loses_its_expiry(self) -> None:
        song_id = await create_song("Temporary")
        await self.make_temporary(song_id, 3)
        playlist_id = await self.save_playlist([])
        self.drain_messages()

        entry = {
            "song_id": song_id,
            "source_id": None,
        }
        item = {
            "id": playlist_id,
            "songs": [entry],
        }
        async with session_factory() as session:
            await PlaylistService(session).save([item])

        self.assertIsNone((await find_song(song_id)).expires_at)
        self.assertIn(build_change("songs", [song_id]), self.drain_messages())

    async def test_a_temporary_song_that_enters_a_playlist_by_the_sync_of_its_source_loses_its_expiry(self) -> None:
        song_id = await create_song("Temporary", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        await self.make_temporary(song_id, 3)
        source = {
            "id": str(uuid.uuid4()),
            "type": FAKE_TYPE,
            "ref": {"keys": ["a"]},
            "options": {},
            "sync_deletes": False,
            "sync_interval_hours": None,
        }
        playlist_id = await self.save_playlist([source])
        async with session_factory() as session:
            await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=source["id"],
                                                           session=session, user=self.build_caller())
        self.drain_messages()

        await self.run_due_works()

        self.assertIsNone((await find_song(song_id)).expires_at)
        self.assertIn(build_change("songs", [song_id]), self.drain_messages())

    # endregion

    # region By hand

    async def test_adding_by_hand_to_a_radio_does_not_touch_the_expiry(self) -> None:
        song_id = await create_song("Temporary")
        await self.make_temporary(song_id, 3)
        expires_at = (await find_song(song_id)).expires_at

        async with session_factory() as session:
            list_filter = {
                "filters": {
                    "ids": [song_id],
                },
            }
            await RadioController().add_songs(radio_id=self.radio_id, list_filter=list_filter, session=session,
                                              user=self.build_caller())

        self.assertEqual((await find_song(song_id)).expires_at, expires_at)
        self.assertEqual(await self.list_queue(), [("Temporary", RadioSongOrigin.HAND)])

    async def test_making_a_song_permanent_removes_its_clock(self) -> None:
        song_id = await create_song("Temporary")
        await self.make_temporary(song_id, 3)

        await save_song_values(song_id, {"expires_at": None})

        self.assertIsNone((await find_song(song_id)).expires_at)

    # endregion
