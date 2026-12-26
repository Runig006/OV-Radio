import ov_radio.testing.test_environment  # noqa: F401

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.work import Work
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

# Types only these tests run
PARENT_TYPE = 90
CHILD_TYPE = 91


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


class TestWorkParents(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        self.parent_worker = FakeParentWorker()
        self.child_worker = FakeChildWorker()
        self.addCleanup(BasicPipelineWorker.workers_by_type.pop, PARENT_TYPE)
        self.addCleanup(BasicPipelineWorker.workers_by_type.pop, CHILD_TYPE)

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
