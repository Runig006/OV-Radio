import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker
from ov_radio.workers.pipelines.download_worker import get_download_worker

# Types only these tests run
PARENT_TYPE = 90
CHILD_TYPE = 91
EMPTY_PARENT_TYPE = 92


@dataclass
class CountResult:
    # What a fake work gives back
    count: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "count": self.count,
        }


class FakeParentWorker(BasicPipelineWorker):
    # A parent that asks for two children and then gives back the sum of their counts, or fails when one failed
    WORK_TYPES = (PARENT_TYPE,)
    NAME = "fakeparent"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"

    async def run_due_work(self, work: Work) -> ChildWorks | CountResult:
        if work.payload.get("step") is None:
            payload = dict(work.payload)
            payload["step"] = "sum"
            children = []
            for number in range(2):
                child = {
                    "key": f"child_{number}",
                    "type": CHILD_TYPE,
                    "payload": {
                        "count": number + 1,
                    },
                }
                children.append(child)
            return ChildWorks(payload=payload, works=children)
        async with session_factory() as session:
            children = await WorkService(session).find_child_works([work.id])
        total = 0
        for child in children:
            if child.last_error is not None:
                raise PermanentError(child.last_error)
            total += child.result["count"]
        return CountResult(count=total)


class FakeChildWorker(BasicPipelineWorker):
    # A child gives back its count, or fails for good with the error of its payload after keeping a partial result
    WORK_TYPES = (CHILD_TYPE,)
    NAME = "fakechild"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"

    async def run_due_work(self, work: Work) -> CountResult:
        if work.payload.get("error") is not None:
            payload = dict(work.payload)
            payload["result"] = {
                "count": 0,
            }
            item = {
                "id": work.id,
                "payload": payload,
            }
            async with session_factory() as session:
                await WorkService(session).save([item])
            raise PermanentError(work.payload["error"])
        return CountResult(count=work.payload["count"])


class FakeEmptyParentWorker(BasicPipelineWorker):
    # A parent whose flow asks for children and gives no works: a mistake of the flow, so a failure of the work
    WORK_TYPES = (EMPTY_PARENT_TYPE,)
    NAME = "fakeempty"
    MAX_ATTEMPTS_KEY = "downloads.max_attempts"

    async def run_due_work(self, work: Work) -> ChildWorks:
        return ChildWorks(payload={}, works=[])


class TestWorkParents(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.parent_worker = FakeParentWorker()
        self.child_worker = FakeChildWorker()
        self.empty_worker = FakeEmptyParentWorker()
        self.addCleanup(BasicPipelineWorker.workers_by_type.pop, PARENT_TYPE)
        self.addCleanup(BasicPipelineWorker.workers_by_type.pop, CHILD_TYPE)
        self.addCleanup(BasicPipelineWorker.workers_by_type.pop, EMPTY_PARENT_TYPE)

    # region Helpers

    async def save_parent(self) -> int:
        item = {
            "type": PARENT_TYPE,
            "payload": {},
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def save_work(self, work_type: int, payload: dict[str, Any], is_ended: bool = False) -> int:
        item = {
            "type": work_type,
            "payload": payload,
            "run_at": utc_now(),
        }
        if is_ended:
            item["run_at"] = None
            item["ended_at"] = utc_now()
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    def build_source(self, source_type: str, ref_id: int) -> dict[str, Any]:
        return {
            "type": source_type,
            "ref": {"id": ref_id},
            "options": {},
        }

    def build_radio_source_values(self, radio_id: int, source: dict[str, Any]) -> dict[str, Any]:
        return {
            "radio_id": radio_id,
            "source": source,
        }

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        if not works:
            return None
        return works[0]

    async def find_children(self, parent_id: int) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_child_works([parent_id])

    async def run_child_again(self, child_id: int) -> None:
        # What a retry does: the work loses its end and its result and is due now
        item = {
            "id": child_id,
            "ended_at": None,
            "result": None,
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

    # endregion

    async def test_a_parent_waits_without_a_run_at_and_its_children_are_due_with_its_id_and_their_keys(self) -> None:
        parent_id = await self.save_parent()
        self.child_worker.event.clear()

        await self.parent_worker.run_work(parent_id)

        parent = await self.find_work(parent_id)
        self.assertIsNone(parent.run_at)
        self.assertIsNone(parent.ended_at)
        self.assertEqual(parent.payload, {"step": "sum"})
        children = await self.find_children(parent_id)
        keys = []
        for child in children:
            keys.append(child.key)
            self.assertLessEqual(child.run_at, utc_now())
            self.assertEqual(child.parent_id, parent_id)
        self.assertEqual(keys, ["child_0", "child_1"])
        self.assertTrue(self.child_worker.event.is_set())

    async def test_the_last_child_that_ends_wakes_the_parent_which_ends_with_its_result(self) -> None:
        parent_id = await self.save_parent()
        await self.parent_worker.run_work(parent_id)
        children = await self.find_children(parent_id)

        await self.child_worker.run_work(children[0].id)
        self.assertIsNone((await self.find_work(parent_id)).run_at)
        self.parent_worker.event.clear()
        await self.child_worker.run_work(children[1].id)

        self.assertLessEqual((await self.find_work(parent_id)).run_at, utc_now())
        self.assertTrue(self.parent_worker.event.is_set())
        await self.parent_worker.run_work(parent_id)
        parent = await self.find_work(parent_id)
        self.assertEqual(parent.result, {"count": 3})
        self.assertIsNone(parent.last_error)
        self.assertIsNotNone(parent.ended_at)
        self.assertIsNone(parent.run_at)

    async def test_the_works_stay_with_their_results_once_they_ended(self) -> None:
        parent_id = await self.save_parent()

        await self.run_due_works([PARENT_TYPE, CHILD_TYPE])

        for child in await self.find_children(parent_id):
            self.assertIsNone(child.run_at)
            self.assertIsNotNone(child.ended_at)
            self.assertEqual(child.result, {"count": child.payload["count"]})
        self.assertEqual((await self.find_work(parent_id)).result, {"count": 3})
        async with session_factory() as session:
            due = await WorkService(session).find_next_due_work([PARENT_TYPE, CHILD_TYPE], utc_now(), [])
        self.assertIsNone(due)

    async def test_a_child_that_fails_for_good_gives_its_error_and_what_it_kept_and_the_parent_decides(self) -> None:
        parent_id = await self.save_parent()
        await self.parent_worker.run_work(parent_id)
        children = await self.find_children(parent_id)
        item = {
            "id": children[0].id,
            "payload": {
                "error": "The child broke",
            },
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.run_due_works([PARENT_TYPE, CHILD_TYPE])

        failed = await self.find_work(children[0].id)
        self.assertEqual(failed.last_error, "The child broke")
        self.assertEqual(failed.result, {"count": 0})
        self.assertIsNotNone(failed.ended_at)
        parent = await self.find_work(parent_id)
        self.assertEqual(parent.last_error, "The child broke")
        self.assertIsNone(parent.result)
        self.assertIsNotNone(parent.ended_at)

    async def test_deleting_a_parent_deletes_its_children(self) -> None:
        parent_id = await self.save_parent()
        await self.run_due_works([PARENT_TYPE, CHILD_TYPE])

        async with session_factory() as session:
            await WorkService(session).delete([parent_id])

        async with session_factory() as session:
            self.assertEqual(await session.scalar(select(func.count(Work.id))), 0)

    async def test_a_child_whose_parent_was_deleted_meanwhile_ends_quietly(self) -> None:
        parent_id = await self.save_parent()
        await self.parent_worker.run_work(parent_id)
        child = (await self.find_children(parent_id))[0]
        async with session_factory() as session:
            await WorkService(session).delete([parent_id])

        with self.assertLogs("ov_radio.workers", level="INFO") as logs:
            await self.child_worker.finish_work(child, {"count": 1}, None)

        self.assertIn(f"Work {child.id} ended, but it is not there any more", logs.output[-1])

    async def test_a_parent_never_waits_for_no_children(self) -> None:
        parent_id = await self.save_parent()
        parent = await self.find_work(parent_id)

        with self.assertRaisesRegex(ValueError, f"Work {parent_id} waits for no children"):
            await self.parent_worker.wait_for_children(parent, ChildWorks(payload={}, works=[]))

    async def test_taking_away_the_end_of_a_work_lets_it_run_again(self) -> None:
        parent_id = await self.save_parent()
        await self.run_due_works([PARENT_TYPE, CHILD_TYPE])
        child = (await self.find_children(parent_id))[0]
        await self.run_child_again(child.id)

        async with session_factory() as session:
            due = await WorkService(session).find_next_due_work([CHILD_TYPE], utc_now(), [])
            open_child = await WorkService(session).find_open_work(CHILD_TYPE, {"count": 1})
        self.assertEqual(due.id, child.id)
        self.assertEqual(open_child.id, child.id)

    async def test_a_child_run_again_after_its_parent_ended_leaves_the_parent_as_it_ended(self) -> None:
        parent_id = await self.save_parent()
        await self.run_due_works([PARENT_TYPE, CHILD_TYPE])
        ended_parent = await self.find_work(parent_id)
        child = (await self.find_children(parent_id))[0]
        await self.run_child_again(child.id)

        run_ids = await self.run_due_works([PARENT_TYPE, CHILD_TYPE])

        self.assertEqual(run_ids, [child.id])
        self.assertIsNotNone((await self.find_work(child.id)).ended_at)
        parent = await self.find_work(parent_id)
        self.assertIsNone(parent.run_at)
        self.assertEqual(parent.ended_at, ended_parent.ended_at)
        self.assertEqual(parent.result, {"count": 3})

    async def test_a_parent_that_asks_for_no_children_spends_its_attempts_and_ends_given_up(self) -> None:
        await self.save_setting("downloads.max_attempts", 2)
        work_id = await self.save_work(EMPTY_PARENT_TYPE, {})

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.empty_worker.run_work(work_id)

        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 1)
        self.assertIsNone(work.ended_at)
        self.assertGreater(work.run_at, utc_now())
        self.assertEqual(work.last_error, f"Work {work_id} waits for no children")
        item = {
            "id": work_id,
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            await WorkService(session).save([item])

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.empty_worker.run_work(work_id)

        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 2)
        self.assertIsNotNone(work.ended_at)
        self.assertIsNone(work.run_at)
        self.assertEqual(work.last_error, f"Work {work_id} waits for no children")

    async def test_an_open_work_is_found_by_its_radio_the_type_of_its_source_and_the_rest_of_its_values(self) -> None:
        alpha = self.build_source("alpha", 1)
        beta = self.build_source("beta", 1)
        open_id = await self.save_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(1, alpha))
        await self.save_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(1, alpha))
        await self.save_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(2, alpha))
        await self.save_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(1, beta))
        await self.save_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(3, alpha), is_ended=True)

        async with session_factory() as session:
            work_service = WorkService(session)
            same = await work_service.find_open_work(WorkType.RADIO_SOURCE, self.build_radio_source_values(1, alpha))
            other_ref = await work_service.find_open_work(
                WorkType.RADIO_SOURCE, self.build_radio_source_values(1, self.build_source("alpha", 2))
            )
            other_type = await work_service.find_open_work(
                WorkType.RADIO_SOURCE, self.build_radio_source_values(2, beta)
            )
            ended = await work_service.find_open_work(
                WorkType.RADIO_SOURCE, self.build_radio_source_values(3, alpha)
            )
            other_work_type = await work_service.find_open_work(
                WorkType.IMPORT, self.build_radio_source_values(1, alpha)
            )

        self.assertEqual(same.id, open_id)
        self.assertIsNone(other_ref)
        self.assertIsNone(other_type)
        self.assertIsNone(ended)
        self.assertIsNone(other_work_type)

    async def test_the_songs_of_the_open_works_of_the_types_are_the_ones_known(self) -> None:
        await self.save_work(WorkType.IMPORT, {"song_ids": [1, 2]})
        await self.save_work(WorkType.SONG_DOWNLOAD, {"song_ids": [2, 3]})
        await self.save_work(WorkType.IMPORT, {"song_ids": [4]}, is_ended=True)
        await self.save_work(WorkType.META, {"song_ids": [5]})
        await self.save_work(WorkType.IMPORT, {"source": self.build_source("alpha", 1)})

        async with session_factory() as session:
            song_ids = await WorkService(session).find_song_ids_of_open_works([WorkType.SONG_DOWNLOAD, WorkType.IMPORT])

        self.assertEqual(song_ids, {1, 2, 3})

    async def test_two_calls_at_once_queue_the_same_songs_once(self) -> None:
        worker = get_download_worker()

        answers = await asyncio.gather(worker.queue_songs([7, 8], None), worker.queue_songs([7, 8], None))

        self.assertEqual(sorted(answers[0] + answers[1]), [7, 8])
        async with session_factory() as session:
            count = await session.scalar(select(func.count(Work.id)).where(Work.type == WorkType.IMPORT))
        self.assertEqual(count, 1)

    async def test_two_calls_at_once_queue_the_same_radio_source_once(self) -> None:
        worker = get_download_worker()
        source = self.build_source("alpha", 1)

        answers = await asyncio.gather(
            worker.queue_radio_source(1, source, None), worker.queue_radio_source(1, source, None)
        )

        self.assertEqual(sorted(answers), [False, True])
        async with session_factory() as session:
            count = await session.scalar(select(func.count(Work.id)).where(Work.type == WorkType.RADIO_SOURCE))
        self.assertEqual(count, 1)
