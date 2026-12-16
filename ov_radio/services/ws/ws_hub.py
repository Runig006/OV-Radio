import asyncio
from functools import lru_cache


class WsHub:
    # The open WS connections, one queue each; a message goes to all of them. Everything runs in the thread of the loop

    def __init__(self) -> None:
        self.queues: set[asyncio.Queue] = set()

    def open_queue(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.queues.add(queue)
        return queue

    def close_queue(self, queue: asyncio.Queue) -> None:
        self.queues.discard(queue)

    def publish_change(self, kind: str, saved_ids: list[int], deleted_ids: list[int]) -> None:
        # Only ids: the front reads again the rows it shows
        message = {
            "kind": kind,
            "saved": saved_ids,
            "deleted": deleted_ids,
        }
        for queue in self.queues:
            queue.put_nowait(message)


@lru_cache
def get_ws_hub() -> WsHub:
    # Process-wide hub
    return WsHub()
