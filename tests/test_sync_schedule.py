import asyncio
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from collections.abc import AsyncIterator
from typing import Any

from ov_radio.testing.database_test_case import DatabaseTestCase

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.song import Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import make_source_form
from ov_radio.workers.pipelines.download_worker import DownloadWorker

FAKE_NAME = "fakesync"
FAKE_SOURCE_TYPE = "fakesync.test"
FAKE_PRIORITY = 10
# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5


class FakeSyncModule(Module):
    # Takes every source of its type: it answers no songs, as a source that has nothing new, or raises the failure a
    # test sets
    def __init__(self, name: str) -> None:
        self.name = name
        self.version = "1"
        self.calls: list[str] = []
        self.failure: str | None = None

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(FAKE_SOURCE_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> AsyncIterator[tuple[Song, bool]]:
        self.calls.append(source["ref"]["ids"][0])
        if self.failure is not None:
            raise RuntimeError(self.failure)
        return self.iterate_songs()

    async def iterate_songs(self) -> AsyncIterator[tuple[Song, bool]]:
        for song in []:
            yield song, False


def source_entry(**fields: Any) -> dict[str, Any]:
    # A source as the API sends it new: no sync state unless the test gives some. Its ref names it, for the module
    source_id = str(uuid.uuid4())
    source = {
        "id": source_id,
        "type": FAKE_SOURCE_TYPE,
        "ref": {"ids": [source_id]},
        "options": {},
        "sync_deletes": False,
        "sync_interval_hours": None,
        "synced_at": None,
        "attempted_at": None,
        "last_error": None,
    }
    source.update(fields)
    return source


def playlist_item(sources: list[dict[str, Any]], user_id: int) -> dict[str, Any]:
    return {
        "users": [{"user_id": user_id, "can_edit": True}],
        "name": "Playlist",
        "public": False,
        "sources": sources,
    }


class TestSyncSchedule(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeSyncModule(FAKE_NAME)
        loaded = self.add_module(FAKE_NAME, self.module, FAKE_PRIORITY)
        await get_module_registry().start_module(loaded)
        self.worker = DownloadWorker()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.flush()
            self.user_id = user.id
            await session.commit()
            await self.worker.register_download_settings(SettingService(session))

    async def cancel_task(self, task: asyncio.Task) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # region Helpers

    def build_caller(self) -> User:
        # The owner as the controller gets it from the session: one that makes playlists and brings songs
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value, Permission.PLAYLISTS_CREATE.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    async def save_playlist(self, item: dict[str, Any]) -> int:
        # Saved the way the API saves it, so the works of its sources follow as the app does them
        async with session_factory() as session:
            saved = await PlaylistController().save_models(items=[item], session=session, user=self.build_caller())
        return saved[0]["id"]

    async def read_source(self, playlist_id: int, source_id: str) -> dict[str, Any]:
        async with session_factory() as session:
            playlists = await PlaylistService(session).find_by_ids([playlist_id])
        for source in playlists[0].sources:
            if source["id"] == source_id:
                return dict(source)
        raise LookupError(f"Source {source_id} is not in playlist {playlist_id}")

    async def find_work(self, playlist_id: int, source_id: str) -> Work | None:
        # The open sync of the source
        async with session_factory() as session:
            return await WorkService(session).find_open_source_work(source_id, [])

    async def save_work(self, item: dict[str, Any]) -> None:
        async with session_factory() as session:
            await WorkService(session).save([item])

    async def sync_now(self, playlist_id: int) -> None:
        async with session_factory() as session:
            await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=None, session=session,
                                                           user=self.build_caller())

    async def set_max_attempts(self, value: int) -> None:
        async with session_factory() as session:
            setting_service = SettingService(session)
            setting_id = await setting_service.find_id_by_key("downloads.max_attempts")
            await setting_service.save([{"id": setting_id, "value": value}])

    async def set_interval(self, playlist_id: int, source_id: str, hours: int | None) -> None:
        # Changes the interval the way the editor does: the playlist comes back with its sources
        source = await self.read_source(playlist_id, source_id)
        source["sync_interval_hours"] = hours
        await self.save_playlist({"id": playlist_id, "sources": [source]})

    async def create_interval_source_synced_an_hour_ago(self, hours: int) -> tuple[int, str, datetime]:
        # An interval source that synced an hour ago: its work is scheduled for the rest of the interval
        synced_at = utc_now() - timedelta(hours=1)
        source = source_entry(sync_interval_hours=hours, attempted_at=synced_at.isoformat(),
                              synced_at=synced_at.isoformat())
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        return playlist_id, source["id"], synced_at

    # endregion

    # region Sources that are new

    async def test_new_manual_source_syncs_once_on_save_and_ends_with_no_work(self) -> None:
        source = source_entry()
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        work = await self.find_work(playlist_id, source["id"])
        self.assertIsNotNone(work)
        self.assertEqual(work.type, WorkType.SYNC_SOURCE)

        await self.run_due_works()

        self.assertEqual(self.module.calls, [source["id"]])
        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        await self.worker.seed_source_works()
        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        self.assertEqual(self.module.calls, [source["id"]])

    async def test_new_interval_source_is_rescheduled_now_plus_its_hours(self) -> None:
        source = source_entry(sync_interval_hours=6)
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        work = await self.find_work(playlist_id, source["id"])

        before = utc_now()
        await self.run_due_works()
        after = utc_now()

        work = await self.find_work(playlist_id, source["id"])
        self.assertEqual(work.attempts, 0)
        self.assertGreaterEqual(work.run_at, before + timedelta(hours=6))
        self.assertLessEqual(work.run_at, after + timedelta(hours=6))

    async def test_giving_up_on_manual_source_leaves_no_work_and_start_up_does_not_create_one(self) -> None:
        await self.set_max_attempts(1)
        self.module.failure = "boom"
        source = source_entry()
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        work = await self.find_work(playlist_id, source["id"])

        await self.run_due_works()

        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        self.assertEqual((await self.read_source(playlist_id, source["id"]))["last_error"], "boom")
        await self.worker.seed_source_works()
        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        self.assertEqual(self.module.calls, [source["id"]])

    # endregion

    # region Start-up

    async def test_attempted_manual_source_gets_no_work_at_start_up(self) -> None:
        attempted_at = (utc_now() - timedelta(days=1)).isoformat()
        source = source_entry(attempted_at=attempted_at, synced_at=attempted_at)
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))

        await self.worker.seed_source_works()

        self.assertIsNone(await self.find_work(playlist_id, source["id"]))

    async def test_leftover_scheduled_work_of_manual_source_is_deleted_at_start_up(self) -> None:
        # The databases that exist keep the work the old default left: a manual source has none
        attempted_at = (utc_now() - timedelta(days=1)).isoformat()
        source = source_entry(attempted_at=attempted_at, synced_at=attempted_at)
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        await self.save_work({
            "type": WorkType.SYNC_SOURCE,
            "source_id": source["id"],
            "payload": {
                "playlist_id": playlist_id,
                "account_user_id": None,
            },
            "run_at": utc_now() + timedelta(hours=3),
        })

        await self.worker.seed_source_works()

        self.assertIsNone(await self.find_work(playlist_id, source["id"]))

    # endregion

    # region Sync now

    async def test_sync_now_on_manual_source_runs_once_and_leaves_no_work(self) -> None:
        attempted_at = (utc_now() - timedelta(days=1)).isoformat()
        source = source_entry(attempted_at=attempted_at, synced_at=attempted_at)
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))

        await self.sync_now(playlist_id)
        work = await self.find_work(playlist_id, source["id"])
        self.assertIsNotNone(work)
        await self.run_due_works()

        self.assertEqual(self.module.calls, [source["id"]])
        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        await self.worker.seed_source_works()
        self.assertIsNone(await self.find_work(playlist_id, source["id"]))
        self.assertEqual(self.module.calls, [source["id"]])

    async def test_sync_now_work_is_not_moved_by_start_up(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)

        await self.sync_now(playlist_id)
        asked = await self.find_work(playlist_id, source_id)
        await self.worker.seed_source_works()

        self.assertEqual((await self.find_work(playlist_id, source_id)).run_at, asked.run_at)

    async def test_sync_now_clears_the_attempts_and_the_error_of_the_work(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)
        work = await self.find_work(playlist_id, source_id)
        retry_run_at = utc_now() + timedelta(hours=1)
        await self.save_work({"id": work.id, "attempts": 2, "last_error": "Sign in to confirm", "run_at": retry_run_at})

        await self.sync_now(playlist_id)

        work = await self.find_work(playlist_id, source_id)
        self.assertEqual(work.attempts, 0)
        self.assertIsNone(work.last_error)
        self.assertLessEqual(work.run_at, utc_now())

    # endregion

    # region Changes of the editor

    async def test_changing_the_interval_moves_the_scheduled_work(self) -> None:
        playlist_id, source_id, synced_at = await self.create_interval_source_synced_an_hour_ago(6)
        work = await self.find_work(playlist_id, source_id)
        self.assertEqual(work.run_at, synced_at + timedelta(hours=6))

        await self.set_interval(playlist_id, source_id, 2)

        work = await self.find_work(playlist_id, source_id)
        self.assertEqual(work.run_at, synced_at + timedelta(hours=2))

    async def test_changing_to_manual_deletes_the_scheduled_work(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)
        self.assertIsNotNone(await self.find_work(playlist_id, source_id))

        await self.set_interval(playlist_id, source_id, None)

        self.assertIsNone(await self.find_work(playlist_id, source_id))

    # endregion

    # region Works that are not the next scheduled sync

    async def test_retrying_work_is_not_touched_by_a_change(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)
        work = await self.find_work(playlist_id, source_id)
        retry_run_at = utc_now() + timedelta(minutes=5)
        await self.save_work({"id": work.id, "attempts": 2, "run_at": retry_run_at})

        await self.set_interval(playlist_id, source_id, None)

        work = await self.find_work(playlist_id, source_id)
        self.assertEqual(work.attempts, 2)
        self.assertEqual(work.run_at, retry_run_at)

    async def test_parked_work_is_not_touched_by_start_up(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)
        work = await self.find_work(playlist_id, source_id)
        await self.save_work({"id": work.id, "run_at": PARKED_RUN_AT})

        await self.worker.seed_source_works()

        self.assertEqual((await self.find_work(playlist_id, source_id)).run_at, PARKED_RUN_AT)

    async def test_running_work_is_not_touched_by_start_up(self) -> None:
        playlist_id, source_id, _ = await self.create_interval_source_synced_an_hour_ago(6)
        work = await self.find_work(playlist_id, source_id)
        moved_run_at = utc_now() + timedelta(hours=1)
        await self.save_work({"id": work.id, "run_at": moved_run_at})
        running = asyncio.create_task(asyncio.sleep(TIMEOUT_SECONDS))
        self.addAsyncCleanup(self.cancel_task, running)
        self.worker.running_tasks[work.id] = running

        await self.worker.seed_source_works()

        self.assertEqual((await self.find_work(playlist_id, source_id)).run_at, moved_run_at)

    # endregion

    # region Interval counts from the last attempt

    async def test_interval_counts_from_the_last_attempt_not_the_last_sync(self) -> None:
        # The last sync is old and the last attempt, which failed, is recent: the next sync is an interval after that
        # attempt
        synced_at = utc_now() - timedelta(days=3)
        attempted_at = utc_now() - timedelta(hours=1)
        source = source_entry(sync_interval_hours=6, attempted_at=attempted_at.isoformat(),
                              synced_at=synced_at.isoformat())
        playlist_id = await self.save_playlist(playlist_item([source], self.user_id))
        expected_run_at = attempted_at + timedelta(hours=6)

        # The work the save left is in the future: start-up moves it to the attempt plus the interval
        await self.save_work({"id": (await self.find_work(playlist_id, source["id"])).id,
                              "run_at": utc_now() + timedelta(hours=2)})
        await self.worker.seed_source_works()
        self.assertEqual((await self.find_work(playlist_id, source["id"])).run_at, expected_run_at)

        # Without a work, start-up creates one at the attempt plus the interval
        work = await self.find_work(playlist_id, source["id"])
        async with session_factory() as session:
            await WorkService(session).delete([work.id])
        await self.worker.seed_source_works()
        self.assertEqual((await self.find_work(playlist_id, source["id"])).run_at, expected_run_at)

    # endregion
