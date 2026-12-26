import ov_radio.testing.test_environment  # noqa: F401

from datetime import datetime
from typing import Any
from unittest.mock import patch

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.work import WorkType
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker


class TestWorkStatus(DatabaseTestCase):
    # What the works page shows of a worker: the parents that wait for their children are a group of their own

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()

    # region Helpers

    async def save_work(self, work_type: int, run_at: datetime | None, is_ended: bool = False) -> int:
        item = {
            "type": work_type,
            "payload": {},
            "run_at": run_at,
        }
        if is_ended:
            item["ended_at"] = utc_now()
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def read_download_status(self) -> dict[str, Any]:
        async with session_factory() as session:
            status = await WorkerStatusService(session).build_status([get_download_worker()])
        return status["workers"][0]

    def list_ids(self, works: list[dict[str, Any]]) -> list[int]:
        ids = []
        for work in works:
            ids.append(work["id"])
        return ids

    # endregion

    async def test_a_parent_that_waits_for_its_children_is_in_the_waiting_group_and_in_no_other(self) -> None:
        parent_id = await self.save_work(WorkType.IMPORT, None)
        queued_id = await self.save_work(WorkType.IMPORT, utc_now())
        await self.save_work(WorkType.IMPORT, None, is_ended=True)
        await self.save_work(WorkType.META, None)

        status = await self.read_download_status()

        self.assertEqual(self.list_ids(status["waiting"]), [parent_id])
        self.assertEqual(status["waiting_total"], 1)
        self.assertIsNone(status["waiting"][0]["run_at"])
        self.assertEqual(self.list_ids(status["queued"]), [queued_id])
        self.assertEqual(status["scheduled"], [])

    async def test_the_waiting_group_lists_the_oldest_parents_and_counts_all_of_them(self) -> None:
        parent_ids = []
        for number in range(3):
            parent_ids.append(await self.save_work(WorkType.IMPORT, None))

        with patch("ov_radio.services.works.worker_status_service.WAITING_LIMIT", 2):
            status = await self.read_download_status()

        self.assertEqual(self.list_ids(status["waiting"]), parent_ids[:2])
        self.assertEqual(status["waiting_total"], 3)
