import asyncio
from collections.abc import Callable

from aiosendspin.server import SendspinClient

from .cast_receiver import CastReceiver


class Speaker:
    # One speaker the module knows: where it listens, or the Cast device that launches its app, what the core wants of it
    # and how its connection goes. It is filled and read by Speakers, which is the one that connects

    def __init__(self, device_key: str) -> None:
        self.device_key = device_key

        # Where it listens, None while the finder has not found it
        self.url: str | None = None

        # The Cast device that runs its app, None while the cast finder has not found it, and what the app said of itself
        # when it was launched: the client id it connects with and the token to pair with it, which is used once
        self.cast_receiver: CastReceiver | None = None
        self.cast_client_id: str | None = None
        self.cast_pairing_token: str | None = None

        # What the core wants of it, from the radio that has it: None means not set and the speaker keeps its own
        self.is_wanted = False
        self.volume: int | None = None
        self.output_delay_ms: int | None = None

        # The connection: the task that dials it, the client once it is connected and the one that listens to its events
        self.connect_task: asyncio.Task | None = None
        self.client: SendspinClient | None = None
        self.remove_listener: Callable[[], None] | None = None

        # What was ordered and the speaker has not said back yet, with the volume it had before the order
        self.ordered_volume: int | None = None
        self.volume_before_order: int | None = None
        self.ordered_output_delay_ms: int | None = None

        # True once the first state of the connection was compared with what the core wants
        self.is_settled = False

        # True while the output of its radio sends it audio, as RadioOutput tells
        self.is_fed = False
