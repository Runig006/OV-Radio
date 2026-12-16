import asyncio
from functools import lru_cache


class ChangeQueue:
    # In-memory sets for the worker: changed entities, (model name, id), and old file refs to trash.
    # One event wakes the worker for both. It is cleared only by a drain that leaves both sets empty,
    # so a wake-up is never lost: whatever one drain leaves behind keeps the event set. Everything runs
    # in the thread of the loop, so nothing can be added between the emptiness check and the clear.

    def __init__(self) -> None:
        self.changes: set[tuple[str, int]] = set()
        self.trash_refs: set[str] = set()
        self.event = asyncio.Event()

    def add(self, model_name: str, entity_id: int) -> None:
        # Sync on purpose: called from SQLAlchemy sync hooks, in the thread of the loop
        self.changes.add((model_name, entity_id))
        self.event.set()

    def add_trash(self, ref: str) -> None:
        # An old file ref nobody may need any more; the worker checks that before trashing it
        self.trash_refs.add(ref)
        self.event.set()

    def drain(self) -> set[tuple[str, int]]:
        # Take every entity change and empty that set
        drained = self.changes
        self.changes = set()
        self.clear_event_if_empty()
        return drained

    def drain_trash(self) -> set[str]:
        # Take every old ref and empty that set
        drained = self.trash_refs
        self.trash_refs = set()
        self.clear_event_if_empty()
        return drained

    def clear_event_if_empty(self) -> None:
        # The event stays set while the other set still holds something
        if not self.changes and not self.trash_refs:
            self.event.clear()

    async def wait(self) -> None:
        # Wait until there is something to drain
        await self.event.wait()


@lru_cache
def get_change_queue() -> ChangeQueue:
    # Process-wide queue
    return ChangeQueue()
