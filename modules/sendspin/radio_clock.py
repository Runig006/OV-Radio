import time


class RadioClock:
    # The clock of the Sendspin server: the monotonic clock in microseconds. The radio keeps its moments as epoch seconds a
    # fixed offset away from the monotonic clock, so a moment of the radio and a time of the server are the same instant.
    # The offset is the one RadioPlayer holds, never worked out from what the server answers, which ages on the way

    def __init__(self, clock_offset: float) -> None:
        # Seconds that turn the monotonic clock into the epoch time of the radio
        self.clock_offset = clock_offset

    def now_us(self) -> int:
        return time.monotonic_ns() // 1000

    def convert_radio_time_to_server_us(self, radio_time: float) -> int:
        return round((radio_time - self.clock_offset) * 1_000_000)

    def convert_server_us_to_radio_time(self, server_us: int) -> float:
        return server_us / 1_000_000 + self.clock_offset
