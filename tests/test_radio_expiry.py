import ov_radio.testing.test_environment  # noqa: F401

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.ingest.download_controller import DownloadController
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.download_flow import DownloadFlow
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import create_song, find_song, make_external_id, save_song_values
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
    SOURCE_TYPES = (FAKE_TYPE,)

    def __init__(self) -> None:
        self.fail_after: int | None = None

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        if "keys" not in ref:
            raise InvalidRefError("The ref has no keys")

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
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
            works = await WorkService(session).find_works_by_radio_ids([self.radio_id])
        return works[0].id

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

    async def test_a_source_fills_the_queue_as_the_songs_arrive_and_a_retry_loses_and_repeats_nothing(self) -> None:
        work_id = await self.add_radio_source(["a", "b", "c", "d"])
        self.module.fail_after = 2

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await get_download_worker().run_work(work_id)

        # The two songs that came are in the queue already, and the work waits for its retry
        self.assertEqual(await self.list_queue(), [("Song a", RadioSongOrigin.SOURCE), ("Song b", RadioSongOrigin.SOURCE)])
        async with session_factory() as session:
            work = (await WorkService(session).find_by_ids([work_id]))[0]
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.radio_id, self.radio_id)

        self.module.fail_after = None
        await get_download_worker().run_work(work_id)

        titles = []
        for title, origin in await self.list_queue():
            titles.append(title)
            self.assertEqual(origin, RadioSongOrigin.SOURCE)
        self.assertEqual(titles, ["Song a", "Song b", "Song c", "Song d"])
        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_by_ids([work_id]), [])

    async def test_a_source_goes_to_the_end_of_what_the_queue_has(self) -> None:
        by_hand_id = await create_song("By hand")
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [by_hand_id], RadioSongOrigin.HAND)
        work_id = await self.add_radio_source(["a"])

        await get_download_worker().run_work(work_id)

        self.assertEqual(await self.list_queue(), [("By hand", RadioSongOrigin.HAND), ("Song a", RadioSongOrigin.SOURCE)])

    async def test_the_new_songs_of_a_source_are_temporary_for_the_hours_of_the_setting(self) -> None:
        await self.save_setting("radios.song_hours", 2)
        work_id = await self.add_radio_source(["a", "b"])

        await get_download_worker().run_work(work_id)

        for title in ("Song a", "Song b"):
            song = await self.find_song_by_title(title)
            self.assertLess(abs(song.expires_at - (utc_now() + timedelta(hours=2))), TOLERANCE)

    async def test_a_song_that_was_permanent_is_never_given_an_expiry(self) -> None:
        old_id = await create_song("Old", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        work_id = await self.add_radio_source(["a"])

        await get_download_worker().run_work(work_id)

        self.assertEqual(await self.list_queue(), [("Old", RadioSongOrigin.SOURCE)])
        self.assertIsNone((await find_song(old_id)).expires_at)

    async def test_a_temporary_song_that_is_used_again_gets_its_clock_extended(self) -> None:
        old_id = await create_song("Old", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        await self.make_temporary(old_id, 1)
        work_id = await self.add_radio_source(["a"])

        await get_download_worker().run_work(work_id)

        expires_at = (await find_song(old_id)).expires_at
        self.assertLess(abs(expires_at - (utc_now() + timedelta(hours=24))), TOLERANCE)

    async def test_a_new_song_that_a_playlist_has_stays_permanent(self) -> None:
        work_id = await self.add_radio_source(["a", "b"])
        # Created after the work was queued, and a playlist holds it
        song_a_id = await create_song("Song a", external_ids=[make_external_id(FAKE_TYPE, "id", "a")])
        playlist_id = await self.save_playlist([])
        async with session_factory() as session:
            await PlaylistService(session).add_songs(playlist_id, [song_a_id])

        await get_download_worker().run_work(work_id)

        self.assertIsNone((await find_song(song_a_id)).expires_at)
        self.assertIsNotNone((await self.find_song_by_title("Song b")).expires_at)
        self.assertEqual(len(await self.list_queue()), 2)

    async def test_a_song_meta_merged_goes_into_the_queue_as_the_song_it_became(self) -> None:
        kept_id = await create_song("Kept")
        original = DownloadFlow.remember_external_id

        async def remember_then_merge(flow: DownloadFlow, session: AsyncSession, song_id: int,
                                      external_id_by_song_id: dict[int, dict[str, Any]]) -> None:
            await original(flow, session, song_id, external_id_by_song_id)
            async with session_factory() as merge_session:
                await SongService(merge_session).merge(kept_id, [song_id])

        work_id = await self.add_radio_source(["a"])
        with mock.patch.object(DownloadFlow, "remember_external_id", remember_then_merge):
            await get_download_worker().run_work(work_id)

        self.assertEqual(await self.list_queue(), [("Kept", RadioSongOrigin.SOURCE)])

    async def test_the_radio_is_announced_when_its_work_is_queued_and_when_it_ends(self) -> None:
        self.drain_messages()
        work_id = await self.add_radio_source([])
        self.assertIn(build_change("radios", [self.radio_id]), self.drain_messages())

        await get_download_worker().run_work(work_id)

        self.assertIn(build_change("radios", [self.radio_id]), self.drain_messages())

    async def test_a_song_deleted_for_good_meanwhile_is_left_out_and_the_rest_go_on(self) -> None:
        original = DownloadFlow.remember_external_id

        async def remember_then_delete(flow: DownloadFlow, session: AsyncSession, song_id: int,
                                       external_id_by_song_id: dict[int, dict[str, Any]]) -> None:
            await original(flow, session, song_id, external_id_by_song_id)
            if external_id_by_song_id[song_id]["external_id"] == "a":
                async with session_factory() as delete_session:
                    await SongService(delete_session).delete([song_id], trash=False)

        work_id = await self.add_radio_source(["a", "b"])
        with mock.patch.object(DownloadFlow, "remember_external_id", remember_then_delete):
            await get_download_worker().run_work(work_id)

        self.assertEqual(await self.list_queue(), [("Song b", RadioSongOrigin.SOURCE)])

    async def test_the_same_source_of_a_radio_is_queued_once_and_a_single_download_is_another_work(self) -> None:
        await self.add_radio_source(["a"])

        async with session_factory() as session:
            answer = await RadioController().add_source(radio_id=self.radio_id, type=FAKE_TYPE, ref={"keys": ["a"]},
                                                        session=session, user=self.build_caller())
            self.assertEqual(answer, {"queued": False})
            answer = await DownloadController().queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None, session=session,
                                                              user=self.build_caller())
            self.assertEqual(answer, {"queued": True})

    async def test_a_ref_its_module_refuses_is_not_queued(self) -> None:
        async with session_factory() as session:
            with self.assertRaisesRegex(InvalidRefError, "The ref has no keys"):
                await RadioController().add_source(radio_id=self.radio_id, type=FAKE_TYPE, ref={}, session=session,
                                                   user=self.build_caller())
            works = await WorkService(session).find_works_by_radio_ids([self.radio_id])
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
            work = await WorkService(session).find_source_work(playlist_id, source["id"])
        self.drain_messages()

        await get_download_worker().run_work(work.id)

        self.assertIsNone((await find_song(song_id)).expires_at)
        self.assertIn(build_change("songs", [song_id]), self.drain_messages())

    # endregion

    # region By hand

    async def test_adding_by_hand_to_a_radio_does_not_touch_the_expiry(self) -> None:
        song_id = await create_song("Temporary")
        await self.make_temporary(song_id, 3)
        expires_at = (await find_song(song_id)).expires_at

        async with session_factory() as session:
            await RadioController().add_songs(radio_id=self.radio_id, song_ids=[song_id], session=session,
                                              user=self.build_caller())

        self.assertEqual((await find_song(song_id)).expires_at, expires_at)
        self.assertEqual(await self.list_queue(), [("Temporary", RadioSongOrigin.HAND)])

    async def test_making_a_song_permanent_removes_its_clock(self) -> None:
        song_id = await create_song("Temporary")
        await self.make_temporary(song_id, 3)

        await save_song_values(song_id, {"expires_at": None})

        self.assertIsNone((await find_song(song_id)).expires_at)

    # endregion
