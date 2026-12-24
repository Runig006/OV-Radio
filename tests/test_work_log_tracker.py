import asyncio
import logging
import unittest

from ov_radio.workers.pipelines.work_log_tracker import WorkLogTracker
from ov_radio.services.ws.ws_hub import get_ws_hub

LOGGER_NAME = "tests.work_log_tracker"


class TestWorkLogTracker(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.tracker = WorkLogTracker()
        self.tracker.start()
        self.queue = get_ws_hub().open_queue()
        # Its own level: the root one may keep INFO out
        self.logger = logging.getLogger(LOGGER_NAME)
        self.logger.setLevel(logging.INFO)

    async def asyncTearDown(self) -> None:
        self.tracker.stop()
        get_ws_hub().close_queue(self.queue)

    async def run_work(self, work_id: int, texts: list[str]) -> None:
        # The task of a work, as the worker runs it
        self.tracker.track_work(work_id)
        for text in texts:
            self.logger.info(text)

    async def run_work_in_thread(self, work_id: int, text: str) -> None:
        self.tracker.track_work(work_id)
        await asyncio.to_thread(self.logger.warning, text)

    def read_messages(self) -> list[dict]:
        messages = []
        while not self.queue.empty():
            messages.append(self.queue.get_nowait())
        return messages

    async def test_keeps_the_last_line_of_the_work_that_wrote_it(self) -> None:
        await asyncio.create_task(self.run_work(1, ["Reading", "Downloading video abc"]))
        self.assertEqual(self.tracker.find_last_line(1), {"level": "info", "text": "Downloading video abc"})

    async def test_a_line_outside_the_task_of_the_work_is_not_kept(self) -> None:
        await asyncio.create_task(self.run_work(2, []))
        self.logger.info("Something else")
        self.assertIsNone(self.tracker.find_last_line(2))

    async def test_a_line_of_a_thread_of_the_work_is_kept(self) -> None:
        await asyncio.create_task(self.run_work_in_thread(3, "From a thread"))
        self.assertEqual(self.tracker.find_last_line(3), {"level": "warning", "text": "From a thread"})

    async def test_the_front_hears_of_the_first_line_not_of_every_one(self) -> None:
        await asyncio.create_task(self.run_work(4, ["one", "two", "three"]))
        # The publish goes through the loop
        await asyncio.sleep(0)
        self.assertEqual(self.read_messages(), [{"kind": "works", "saved": [4], "deleted": []}])
        self.assertEqual(self.tracker.find_last_line(4)["text"], "three")

    async def test_a_forgotten_work_keeps_no_line(self) -> None:
        await asyncio.create_task(self.run_work(5, ["one"]))
        self.tracker.forget_work(5)
        self.assertIsNone(self.tracker.find_last_line(5))


if __name__ == "__main__":
    unittest.main()
