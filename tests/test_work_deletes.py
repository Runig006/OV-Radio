import ov_radio.testing.test_environment  # noqa: F401

from typing import Any
from unittest.mock import patch

from sqlalchemy import select

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.user import User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker


class TestWorkDeletes(DatabaseTestCase):
    # The works that carry the id of a radio or of a playlist in their payload go with it, and the ones that fail or ask
    # for children after they were deleted end quietly

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.worker = get_download_worker()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id

    # region Helpers

    async def save_radio(self, name: str) -> int:
        item = {
            "name": name,
            "users": [{"user_id": self.user_id, "can_edit": True}],
        }
        async with session_factory() as session:
            radios = await RadioService(session).save([item])
        return radios[0].id

    async def save_playlist(self, name: str) -> int:
        item = {
            "name": name,
            "public": False,
            "sources": [],
            "users": [{"user_id": self.user_id, "can_edit": True}],
        }
        async with session_factory() as session:
            playlists = await PlaylistService(session).save([item])
        return playlists[0].id

    async def save_work(self, work_type: int, payload: dict[str, Any], is_ended: bool = False,
                        parent_id: int | None = None) -> int:
        item = {
            "type": work_type,
            "payload": payload,
            "run_at": utc_now(),
            "parent_id": parent_id,
        }
        if is_ended:
            item["run_at"] = None
            item["ended_at"] = utc_now()
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def list_work_ids(self) -> list[int]:
        async with session_factory() as session:
            result = await session.scalars(select(Work.id).order_by(Work.id))
            return list(result.all())

    async def read_work(self, work_id: int) -> Work:
        async with session_factory() as session:
            return (await WorkService(session).find_by_ids([work_id]))[0]

    async def delete_work(self, work_id: int) -> None:
        async with session_factory() as session:
            await WorkService(session).delete([work_id])

    async def count_works(self) -> int:
        return len(await self.list_work_ids())

    # endregion

    # region Radios and playlists

    async def test_deleting_a_radio_deletes_its_works_with_their_children_open_or_ended(self) -> None:
        radio_id = await self.save_radio("Mix")
        other_id = await self.save_radio("Other")
        discover_id = await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": radio_id})
        await self.save_work(WorkType.SUGGEST, {"count": 1}, parent_id=discover_id)
        await self.save_work(WorkType.RADIO_SOURCE, {"radio_id": radio_id}, is_ended=True)
        await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": radio_id}, is_ended=True)
        kept_discover_id = await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": other_id})
        kept_source_id = await self.save_work(WorkType.RADIO_SOURCE, {"radio_id": other_id}, is_ended=True)

        async with session_factory() as session:
            await RadioService(session).delete([radio_id])

        self.assertEqual(await self.list_work_ids(), [kept_discover_id, kept_source_id])

    async def test_a_radio_made_with_the_id_of_a_deleted_one_inherits_none_of_its_works(self) -> None:
        radio_id = await self.save_radio("Mix")
        await self.save_work(WorkType.RADIO_SOURCE, {"radio_id": radio_id})
        await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": radio_id}, is_ended=True)
        async with session_factory() as session:
            await RadioService(session).delete([radio_id])

        new_id = await self.save_radio("New")

        self.assertEqual(new_id, radio_id)
        self.assertEqual(await self.count_works(), 0)
        async with session_factory() as session:
            work_service = WorkService(session)
            self.assertEqual(await work_service.find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, [new_id]), [])
            self.assertEqual(await work_service.find_open_works_by_radio_ids(WorkType.ADD_DISCOVER, [new_id]), [])

    async def test_deleting_a_playlist_deletes_its_syncs_with_their_children(self) -> None:
        playlist_id = await self.save_playlist("Mine")
        other_id = await self.save_playlist("Other")
        sync_id = await self.save_work(WorkType.SYNC_SOURCE, {"playlist_id": playlist_id})
        await self.save_work(WorkType.DOWNLOAD, {"count": 1}, parent_id=sync_id)
        await self.save_work(WorkType.SYNC_SOURCE, {"playlist_id": playlist_id}, is_ended=True)
        kept_sync_id = await self.save_work(WorkType.SYNC_SOURCE, {"playlist_id": other_id})

        # A radio that has the same number as the playlist keeps its works
        kept_source_id = await self.save_work(WorkType.RADIO_SOURCE, {"radio_id": playlist_id})

        async with session_factory() as session:
            await PlaylistService(session).delete([playlist_id])

        self.assertEqual(await self.list_work_ids(), [kept_sync_id, kept_source_id])

    async def test_the_works_of_a_radio_are_deleted_in_batches(self) -> None:
        radio_id = await self.save_radio("Mix")
        other_id = await self.save_radio("Other")
        for number in range(5):
            await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": radio_id}, is_ended=True)
        kept_id = await self.save_work(WorkType.ADD_DISCOVER, {"radio_id": other_id})

        with patch("ov_radio.services.crud.work_service.DELETE_BATCH_SIZE", 2):
            async with session_factory() as session:
                await RadioService(session).delete([radio_id])

        self.assertEqual(await self.list_work_ids(), [kept_id])

    # endregion

    # region Works deleted while they run

    async def save_deleted_work(self) -> Work:
        # The work as the worker read it before it was deleted with its radio, its playlist or its parent
        work_id = await self.save_work(WorkType.IMPORT, {"song_ids": [1]})
        work = await self.read_work(work_id)
        await self.delete_work(work_id)
        return work

    def assert_ended_quietly(self, work: Work, logs: Any) -> None:
        self.assertIn(f"Work {work.id} is not there any more", logs.output[-1])

    async def test_a_work_deleted_while_it_runs_is_not_parked_for_its_module(self) -> None:
        work = await self.save_deleted_work()

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.worker.park_work(work, "Module off")

        self.assert_ended_quietly(work, logs)
        self.assertEqual(await self.count_works(), 0)

    async def test_a_work_deleted_while_it_runs_is_not_blocked_for_its_module(self) -> None:
        work = await self.save_deleted_work()

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.worker.save_blocked_run_at(work.id, utc_now(), "Blocked")

        self.assert_ended_quietly(work, logs)
        self.assertEqual(await self.count_works(), 0)

    async def test_a_work_deleted_while_it_runs_does_not_save_its_failure(self) -> None:
        work = await self.save_deleted_work()

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.worker.save_work_failure(work, "It broke")

        self.assert_ended_quietly(work, logs)
        self.assertEqual(await self.count_works(), 0)

    async def test_a_work_deleted_while_it_runs_does_not_give_up(self) -> None:
        work = await self.save_deleted_work()

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.worker.give_up_work(work, "It broke", 5)

        self.assert_ended_quietly(work, logs)
        self.assertEqual(await self.count_works(), 0)

    async def test_a_work_deleted_while_it_runs_does_not_wait_for_children(self) -> None:
        work = await self.save_deleted_work()
        child = {
            "key": "child",
            "type": WorkType.META,
            "payload": {},
        }

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.worker.wait_for_children(work, ChildWorks(payload={"step": "next"}, works=[child]))

        self.assertIn(f"Work {work.id} asked for children, but it is not there any more", logs.output[-1])
        self.assertEqual(await self.count_works(), 0)

    # endregion
