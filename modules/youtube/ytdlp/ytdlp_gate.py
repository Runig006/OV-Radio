import asyncio
import time
from collections.abc import Awaitable, Callable


class YtdlpGate:
    # Spaces the start of the yt-dlp calls that go to YouTube: at least wait_seconds from the start of one to the start
    # of the next, whatever work makes them. Each call takes its turn at once, without a lock, and sleeps until it comes,
    # so nothing is held while yt-dlp runs. The clock and the sleep are parameters for the tests

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.clock = clock
        self.sleep = sleep

        # When the last turn given starts
        self.next_start_at = 0.0

    async def wait_turn(self, wait_seconds: int) -> None:
        now = self.clock()
        previous_start_at = self.next_start_at
        start_at = max(now, previous_start_at)
        self.next_start_at = start_at + wait_seconds
        if start_at <= now:
            return
        try:
            await self.sleep(start_at - now)
        except asyncio.CancelledError:
            # The turn is given back when nobody took the one after it, so a cancelled call does not delay the others
            if self.next_start_at == start_at + wait_seconds:
                self.next_start_at = previous_start_at
            raise
