import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from ov_radio.database.base import utc_now
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.module_block import ModuleBlock
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# The first block lasts an hour and each one in a row doubles it, 6 hours at most
FIRST_BLOCK_HOURS = 1
MAXIMUM_BLOCK_HOURS = 6

# A work that finds the module being tested looks again after this
PROBE_WAIT_SECONDS = 30


class ModuleBlocks:
    # The refusals of the outside services, by module name and account id (None for the calls without account), in memory
    # only: what a service refuses one account does not stop the others. An account that is blocked is not used until the
    # time has passed; then one work goes as the probe and the others keep waiting. A probe that ends well lifts the
    # block, one that is refused blocks again for twice as long, and one that ends in another way is released with the
    # block as it was. A block removed by hand starts from zero and leaves the next call as a probe, so the works do not
    # all go at once against a service that may still refuse. The clock is a parameter for the tests

    def __init__(self, clock: Callable[[], datetime] = utc_now) -> None:
        self.clock = clock
        self.blocks_by_key: dict[tuple[str, int | None], ModuleBlock] = {}

        # Works whose block is gone: they are due now when the worker gives them their run_at
        self.due_work_ids: set[int] = set()

    def sort_block_key(self, block: ModuleBlock) -> tuple[str, int]:
        return block.module_name, block.account_id or 0

    def list_blocks(self) -> list[ModuleBlock]:
        blocks = list(self.blocks_by_key.values())
        blocks.sort(key=self.sort_block_key)
        return blocks

    def list_module_blocks(self, module_name: str) -> list[ModuleBlock]:
        blocks = []
        for block in self.list_blocks():
            if block.module_name == module_name:
                blocks.append(block)
        return blocks

    def find_block(self, module_name: str, account_id: int | None) -> ModuleBlock | None:
        return self.blocks_by_key.get((module_name, account_id))

    def is_module_blocked(self, module_name: str, account_id: int | None) -> bool:
        block = self.find_block(module_name, account_id)
        if block is None:
            return False
        return block.blocked_until > self.clock()

    def compute_block_duration(self, count: int) -> timedelta:
        hours = min(FIRST_BLOCK_HOURS * 2 ** (count - 1), MAXIMUM_BLOCK_HOURS)
        return timedelta(hours=hours)

    def publish_change(self) -> None:
        get_ws_hub().publish_change("works", [], [])

    # region Calls

    def begin_module_call(self, module_name: str, account_id: int | None, work_id: int) -> bool:
        # Raises ModuleBlockedError when the account must not be used now: it is blocked, or another work is testing it.
        # True when the call is the probe, which the caller must end with end_probe_well, register_refusal or release_probe
        block = self.find_block(module_name, account_id)
        if block is None:
            return False
        block.waiting_work_ids.discard(work_id)
        if block.blocked_until > self.clock():
            raise ModuleBlockedError(block.error, module_name, account_id)
        if block.probe_work_id is not None and block.probe_work_id != work_id:
            raise ModuleBlockedError(block.error, module_name, account_id)
        block.probe_work_id = work_id
        self.publish_change()
        return True

    @contextmanager
    def guard_module_call(self, module_name: str, account_id: int | None, work_id: int, is_guarded: bool) -> Iterator[bool]:
        # The probe handling of a module call, for the flows that download. A call that is guarded begins as begin_module_call
        # says, and gives True when it is the probe: the caller ends it well with end_probe_well when the call went well. The
        # refusal of the whole service blocks that account, with the module and the account set on the error for the work to
        # wait for the block to end. Whatever way the call ends, a probe that is still the probe is released
        is_probe = False
        if is_guarded:
            is_probe = self.begin_module_call(module_name, account_id, work_id)
        try:
            yield is_probe
        except ModuleBlockedError as error:
            error.module_name = module_name
            error.account_id = account_id
            self.register_refusal(module_name, account_id, work_id, str(error))
            raise
        finally:
            if is_probe:
                self.release_probe(module_name, account_id, work_id)

    def check_module_not_blocked(self, module_name: str, account_id: int | None) -> None:
        # For a call that waited its turn: the block may have come meanwhile
        block = self.find_block(module_name, account_id)
        if block is not None and block.blocked_until > self.clock():
            raise ModuleBlockedError(block.error, module_name, account_id)

    def register_refusal(self, module_name: str, account_id: int | None, work_id: int, error_text: str) -> None:
        # The service refused a call. A block that holds already is not doubled by the works that were running when it
        # came: only the failed probe, or the first refusal, blocks. A refusal while another work is the probe is left to
        # that probe
        now = self.clock()
        block = self.find_block(module_name, account_id)
        if block is None:
            block = ModuleBlock(module_name, account_id, now)
            self.blocks_by_key[(module_name, account_id)] = block
        if block.blocked_until > now:
            return
        if block.probe_work_id is not None and block.probe_work_id != work_id:
            return
        block.count += 1
        block.error = error_text
        block.blocked_until = now + self.compute_block_duration(block.count)
        block.probe_work_id = None
        block.is_release_pending = True
        logger.error(f"Module {module_name} (account {account_id}) is blocked until {block.blocked_until.isoformat()} UTC: {error_text}")
        self.publish_change()

    def end_probe_well(self, module_name: str, account_id: int | None, work_id: int) -> None:
        # The service answered the probe: the block goes away and its waiting works are due now. A work that is not the
        # probe any more says nothing of the block there is now
        block = self.find_block(module_name, account_id)
        if block is None or block.probe_work_id != work_id:
            return
        del self.blocks_by_key[(module_name, account_id)]
        self.due_work_ids.update(block.waiting_work_ids)
        logger.info(f"Module {module_name} (account {account_id}) is not blocked any more")
        self.publish_change()

    def release_probe(self, module_name: str, account_id: int | None, work_id: int) -> None:
        # The probe ended in another way than a refusal or success: the block stays and the next due work can test it
        block = self.find_block(module_name, account_id)
        if block is None or block.probe_work_id != work_id:
            return
        block.probe_work_id = None
        block.is_release_pending = True
        self.publish_change()

    # endregion

    # region Waiting works

    def add_waiting_work(self, module_name: str, account_id: int | None, work_id: int) -> None:
        # A block that ended meanwhile has nothing to wait for
        block = self.find_block(module_name, account_id)
        if block is None:
            return
        block.waiting_work_ids.add(work_id)

    def find_work_run_at(self, module_name: str, account_id: int | None) -> datetime:
        # When a work that was refused by the account is due: when the block ends, a little later while another work tests
        # the account, now when nothing holds it
        now = self.clock()
        block = self.find_block(module_name, account_id)
        if block is None:
            return now
        if block.blocked_until > now:
            return block.blocked_until
        if block.probe_work_id is not None:
            return now + timedelta(seconds=PROBE_WAIT_SECONDS)
        return now

    def remove_block(self, module_name: str) -> None:
        # By hand or by a change of the module: every block of the module from zero, the next call of each is a probe and
        # the waiting works are due now
        blocks = self.list_module_blocks(module_name)
        if not blocks:
            return
        for block in blocks:
            self.reset_block(block)
        self.publish_change()

    def reset_account_block(self, module_name: str, account_id: int | None) -> None:
        # By hand: the block of one account from zero, and the works that wait for it are due now
        self.reset_block(self.blocks_by_key[(module_name, account_id)])
        self.publish_change()

    def reset_block(self, block: ModuleBlock) -> None:
        block.blocked_until = self.clock()
        block.count = 0
        block.probe_work_id = None
        self.due_work_ids.update(block.waiting_work_ids)
        block.waiting_work_ids.clear()
        logger.info(f"Block of module {block.module_name} (account {block.account_id}) removed")

    def remove_account_block(self, module_name: str, account_id: int | None) -> None:
        # An account was connected or deleted: its block goes away, and every work that waits for the module is due now
        # without lifting the other blocks. Each work chooses its account again and waits again if that one is blocked: until
        # then it waits for none, or the release of a block that stays would put it to sleep again
        for block in self.list_module_blocks(module_name):
            self.due_work_ids.update(block.waiting_work_ids)
            block.waiting_work_ids.clear()
        if (module_name, account_id) in self.blocks_by_key:
            del self.blocks_by_key[(module_name, account_id)]
            logger.info(f"Block of module {module_name} (account {account_id}) removed")
        self.publish_change()

    def take_releases(self) -> list[dict[str, Any]]:
        # The run_at the worker has to save in the waiting works, each with its work ids; the works whose block is over
        # are not waiting any more
        now = self.clock()
        releases = []
        if self.due_work_ids:
            release = {
                "run_at": now,
                "work_ids": sorted(self.due_work_ids),
            }
            releases.append(release)
            self.due_work_ids = set()
        for block in self.list_blocks():
            if not block.is_release_pending or block.probe_work_id is not None:
                continue
            block.is_release_pending = False
            if not block.waiting_work_ids:
                continue
            if block.blocked_until > now:
                release = {
                    "run_at": block.blocked_until,
                    "work_ids": sorted(block.waiting_work_ids),
                }
                releases.append(release)
                continue
            release = {
                "run_at": now,
                "work_ids": sorted(block.waiting_work_ids),
            }
            releases.append(release)
            block.waiting_work_ids.clear()
        return releases

    # endregion
