import asyncio
import time


class RequestPacer:
    # Turns of the requests to MusicBrainz: one every `seconds`, never two at once

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.last_turn: float | None = None
        self.lock = asyncio.Lock()

    async def wait_turn(self) -> None:
        async with self.lock:
            if self.last_turn is not None:
                elapsed = time.monotonic() - self.last_turn
                if elapsed < self.seconds:
                    await asyncio.sleep(self.seconds - elapsed)
            self.last_turn = time.monotonic()
