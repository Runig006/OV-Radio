import asyncio
import logging
import time
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from ov_radio.services.ws.ws_hub import get_ws_hub

# The work the running task belongs to; the tasks and threads it starts inherit it
current_work_id: ContextVar[int | None] = ContextVar("current_work_id", default=None)

# A new line reaches the front at most this often per work; the line is kept meanwhile and goes with the next read
PUBLISH_SECONDS = 2.0

# Longest text kept of a line
MAX_LINE_CHARS = 300


class WorkLogTracker(logging.Handler):
    # A handler of the root logger that keeps the last line each running work wrote, by itself or through the modules it
    # calls, so the works page shows what it is doing. Only what passes the level of the log is seen

    def __init__(self) -> None:
        super().__init__()
        self.loop: asyncio.AbstractEventLoop | None = None
        # By work id: None until the work writes its first line
        self.last_lines: dict[int, dict[str, Any] | None] = {}
        self.published_at: dict[int, float] = {}

    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        logging.getLogger().addHandler(self)

    def stop(self) -> None:
        logging.getLogger().removeHandler(self)
        self.loop = None

    def track_work(self, work_id: int) -> None:
        # Called inside the task of the work: what that task logs from here on is the line of the work
        current_work_id.set(work_id)
        self.last_lines[work_id] = None
        self.published_at[work_id] = 0.0

    def forget_work(self, work_id: int) -> None:
        self.last_lines.pop(work_id, None)
        self.published_at.pop(work_id, None)

    def find_last_line(self, work_id: int) -> dict[str, Any] | None:
        return self.last_lines.get(work_id)

    def emit(self, record: logging.LogRecord) -> None:
        # A task left behind by a work that already ended has nothing to update
        work_id = current_work_id.get()
        if work_id is None or work_id not in self.last_lines:
            return
        self.last_lines[work_id] = {
            "level": record.levelname.lower(),
            "text": record.getMessage()[:MAX_LINE_CHARS],
        }

        now = time.monotonic()
        if self.loop is None or now - self.published_at.get(work_id, 0.0) < PUBLISH_SECONDS:
            return
        self.published_at[work_id] = now
        # A line can come from a thread of the work: the hub is only touched in the thread of the loop
        self.loop.call_soon_threadsafe(get_ws_hub().publish_change, "works", [work_id], [])


@lru_cache
def get_work_log_tracker() -> WorkLogTracker:
    # Process-wide tracker
    return WorkLogTracker()
