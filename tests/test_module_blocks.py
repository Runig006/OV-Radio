import ov_radio.testing.test_environment  # noqa: F401

import unittest
from datetime import datetime, timedelta
from unittest import mock

from ov_radio.modules import module_blocks
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.module_blocks import ModuleBlocks, PROBE_WAIT_SECONDS

MODULE = "service"
ACCOUNT = None
OTHER_ACCOUNT = 7
REFUSAL = "The service refuses everything"
START = datetime(2026, 1, 1, 12, 0, 0)


class FakeClock:
    # The time of the test: it moves only when the test says so

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now = self.now + timedelta(**delta)


class TestModuleBlocks(unittest.TestCase):

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.blocks = ModuleBlocks(self.clock)
        self.error_log = self.enterContext(mock.patch.object(module_blocks.logger, "error"))

    def refuse_as_probe(self, work_id: int) -> None:
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, work_id))
        self.blocks.register_refusal(MODULE, ACCOUNT, work_id, REFUSAL)

    def test_a_module_without_block_is_called_freely(self) -> None:
        self.assertFalse(self.blocks.begin_module_call(MODULE, ACCOUNT, 1))
        self.assertIsNone(self.blocks.find_block(MODULE, ACCOUNT))
        self.assertFalse(self.blocks.is_module_blocked(MODULE, ACCOUNT))

    def test_the_first_refusal_blocks_for_an_hour(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.blocked_until, START + timedelta(hours=1))
        self.assertEqual(block.count, 1)
        self.assertEqual(block.error, REFUSAL)
        self.assertTrue(self.blocks.is_module_blocked(MODULE, ACCOUNT))

    def test_the_works_running_when_the_block_came_do_not_double_it(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.register_refusal(MODULE, ACCOUNT, 2, REFUSAL)
        self.blocks.register_refusal(MODULE, ACCOUNT, 3, REFUSAL)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.count, 1)
        self.assertEqual(block.blocked_until, START + timedelta(hours=1))

        # One ERROR line for the block, not one per work
        self.assertEqual(self.error_log.call_count, 1)
        self.assertIn("2026-01-01T13:00:00", self.error_log.call_args.args[0])

    def test_a_blocked_module_is_not_called(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)

        with self.assertRaisesRegex(ModuleBlockedError, REFUSAL) as raised:
            self.blocks.begin_module_call(MODULE, ACCOUNT, 2)
        self.assertEqual(raised.exception.module_name, MODULE)
        with self.assertRaises(ModuleBlockedError):
            self.blocks.check_module_not_blocked(MODULE, ACCOUNT)

    def test_each_failed_probe_doubles_the_block_up_to_six_hours(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        durations = []
        for work_id in range(2, 7):
            self.clock.advance(hours=7)
            self.refuse_as_probe(work_id)
            block = self.blocks.find_block(MODULE, ACCOUNT)
            durations.append(block.blocked_until - self.clock.now)

        expected = [timedelta(hours=2), timedelta(hours=4), timedelta(hours=6), timedelta(hours=6), timedelta(hours=6)]
        self.assertEqual(durations, expected)
        self.assertEqual(self.blocks.find_block(MODULE, ACCOUNT).count, 6)

    def test_one_work_tests_the_module_when_the_time_has_passed(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.clock.advance(hours=1)

        self.assertFalse(self.blocks.is_module_blocked(MODULE, ACCOUNT))
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))
        self.assertIsNotNone(self.blocks.find_block(MODULE, ACCOUNT).probe_work_id)
        with self.assertRaises(ModuleBlockedError):
            self.blocks.begin_module_call(MODULE, ACCOUNT, 3)

        # While it tests, a work that comes looks again soon
        self.assertEqual(self.blocks.find_work_run_at(MODULE, ACCOUNT), self.clock.now + timedelta(seconds=PROBE_WAIT_SECONDS))

    def test_a_probe_that_ends_well_lifts_the_block_and_the_waiting_works_are_due(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 11)
        self.clock.advance(hours=1)
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))

        self.blocks.end_probe_well(MODULE, ACCOUNT, 2)
        self.blocks.release_probe(MODULE, ACCOUNT, 2)

        self.assertIsNone(self.blocks.find_block(MODULE, ACCOUNT))
        releases = self.blocks.take_releases()
        self.assertEqual(releases, [{"run_at": self.clock.now, "work_ids": [10, 11]}])
        self.assertEqual(self.blocks.take_releases(), [])
        self.assertFalse(self.blocks.begin_module_call(MODULE, ACCOUNT, 3))

    def test_a_probe_that_is_refused_blocks_again_for_twice_as_long(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.clock.advance(hours=1)

        self.refuse_as_probe(2)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.count, 2)
        self.assertEqual(block.blocked_until, self.clock.now + timedelta(hours=2))
        self.assertIsNone(block.probe_work_id)

        # The waiting works get the end of the new block
        releases = self.blocks.take_releases()
        self.assertEqual(releases, [{"run_at": block.blocked_until, "work_ids": [10]}])

    def test_a_probe_that_ends_in_another_way_is_released_and_the_block_stays(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.clock.advance(hours=1)
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))

        # Another error, a cancel or a pause end here
        self.blocks.release_probe(MODULE, ACCOUNT, 2)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.count, 1)
        self.assertIsNone(block.probe_work_id)
        releases = self.blocks.take_releases()
        self.assertEqual(releases, [{"run_at": self.clock.now, "work_ids": [10]}])

        # The next due work can test it
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 3))

    def test_only_the_probe_releases_the_probe(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.clock.advance(hours=1)
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))

        self.blocks.release_probe(MODULE, ACCOUNT, 99)

        self.assertEqual(self.blocks.find_block(MODULE, ACCOUNT).probe_work_id, 2)

    def test_a_refusal_while_another_work_tests_is_left_to_the_probe(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.clock.advance(hours=1)
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))

        self.blocks.register_refusal(MODULE, ACCOUNT, 3, REFUSAL)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.count, 1)
        self.assertEqual(block.probe_work_id, 2)

    def test_a_removed_block_starts_from_zero_with_the_next_call_as_probe(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.clock.advance(hours=1)
        self.refuse_as_probe(2)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)

        self.blocks.remove_block(MODULE)

        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertEqual(block.count, 0)
        self.assertEqual(block.blocked_until, self.clock.now)
        self.assertIsNone(block.probe_work_id)
        self.assertFalse(self.blocks.is_module_blocked(MODULE, ACCOUNT))
        self.assertEqual(self.blocks.take_releases(), [{"run_at": self.clock.now, "work_ids": [10]}])

        # It is not fully open: one work tests it, the others wait for that one
        self.assertTrue(self.blocks.begin_module_call(MODULE, ACCOUNT, 3))
        with self.assertRaises(ModuleBlockedError):
            self.blocks.begin_module_call(MODULE, ACCOUNT, 4)

        # A refusal after it is the first again: an hour
        self.blocks.register_refusal(MODULE, ACCOUNT, 3, REFUSAL)
        self.assertEqual(self.blocks.find_block(MODULE, ACCOUNT).blocked_until, self.clock.now + timedelta(hours=1))
        self.assertEqual(self.blocks.find_block(MODULE, ACCOUNT).count, 1)

    def test_a_work_waits_until_the_block_ends(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)

        self.assertEqual(self.blocks.find_work_run_at(MODULE, ACCOUNT), START + timedelta(hours=1))
        self.clock.advance(hours=2)
        self.assertEqual(self.blocks.find_work_run_at(MODULE, ACCOUNT), self.clock.now)

    def test_removing_a_block_that_does_not_exist_does_nothing(self) -> None:
        self.blocks.remove_block(MODULE)

        self.assertEqual(self.blocks.list_blocks(), [])
        self.assertEqual(self.blocks.take_releases(), [])

    def test_a_waiting_work_that_starts_stops_waiting(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.clock.advance(hours=1)

        self.blocks.begin_module_call(MODULE, ACCOUNT, 10)

        self.assertEqual(self.blocks.find_block(MODULE, ACCOUNT).waiting_work_ids, set())

    def test_each_account_has_its_own_block(self) -> None:
        self.blocks.register_refusal(MODULE, OTHER_ACCOUNT, 1, REFUSAL)

        self.assertTrue(self.blocks.is_module_blocked(MODULE, OTHER_ACCOUNT))
        self.assertFalse(self.blocks.is_module_blocked(MODULE, ACCOUNT))
        self.assertFalse(self.blocks.begin_module_call(MODULE, ACCOUNT, 2))
        with self.assertRaises(ModuleBlockedError) as raised:
            self.blocks.begin_module_call(MODULE, OTHER_ACCOUNT, 3)
        self.assertEqual(raised.exception.account_id, OTHER_ACCOUNT)
        self.assertEqual([block.account_id for block in self.blocks.list_blocks()], [OTHER_ACCOUNT])

    def test_removing_the_blocks_of_a_module_removes_all_its_accounts(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.register_refusal(MODULE, OTHER_ACCOUNT, 2, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.blocks.add_waiting_work(MODULE, OTHER_ACCOUNT, 11)

        self.blocks.remove_block(MODULE)

        self.assertFalse(self.blocks.is_module_blocked(MODULE, ACCOUNT))
        self.assertFalse(self.blocks.is_module_blocked(MODULE, OTHER_ACCOUNT))
        self.assertEqual(self.blocks.take_releases(), [{"run_at": self.clock.now, "work_ids": [10, 11]}])

    def test_removing_the_block_of_an_account_wakes_every_waiting_work_of_the_module_and_keeps_the_other_blocks(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.register_refusal(MODULE, OTHER_ACCOUNT, 2, REFUSAL)
        self.blocks.add_waiting_work(MODULE, ACCOUNT, 10)
        self.blocks.add_waiting_work(MODULE, OTHER_ACCOUNT, 11)

        self.blocks.remove_account_block(MODULE, OTHER_ACCOUNT)

        self.assertIsNone(self.blocks.find_block(MODULE, OTHER_ACCOUNT))
        block = self.blocks.find_block(MODULE, ACCOUNT)
        self.assertTrue(self.blocks.is_module_blocked(MODULE, ACCOUNT))
        self.assertEqual(block.count, 1)

        # Every waiting work is due now, and the block that stays does not put its own to sleep again
        self.assertEqual(self.blocks.take_releases(), [{"run_at": self.clock.now, "work_ids": [10, 11]}])
        self.assertEqual(block.waiting_work_ids, set())

    def test_resetting_the_block_of_an_account_leaves_the_others_as_they_were(self) -> None:
        self.blocks.register_refusal(MODULE, ACCOUNT, 1, REFUSAL)
        self.blocks.register_refusal(MODULE, OTHER_ACCOUNT, 2, REFUSAL)

        self.blocks.reset_account_block(MODULE, OTHER_ACCOUNT)

        self.assertFalse(self.blocks.is_module_blocked(MODULE, OTHER_ACCOUNT))
        self.assertTrue(self.blocks.is_module_blocked(MODULE, ACCOUNT))


if __name__ == "__main__":
    unittest.main()
