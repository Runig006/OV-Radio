import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.radios.device_hub import get_device_hub

from .cast_finder import CastFinder
from .finder import Finder
from .radio_clock import RadioClock
from .radio_output import RadioOutput
from .speakers import Speakers

logger = logging.getLogger(__name__)


class SendspinModule(Module):
    # The Sendspin speakers of the network: it finds them, tells the DeviceHub, and plays on the ones it is told what their
    # radio sounds, at the time the radio says. The radio is the clock: the module never decides what sounds

    def __init__(self) -> None:
        self.tasks: set[asyncio.Task] = set()
        self.clock: RadioClock | None = None
        self.speakers: Speakers | None = None
        self.finder: Finder | None = None
        self.cast_finder: CastFinder | None = None
        self.outputs_by_radio_id: dict[int, RadioOutput] = {}

    # region Module

    async def register_module_settings(self, setting_service: SettingService) -> None:
        port_limits = {
            "min": 1024,
            "max": 65535,
        }
        await setting_service.register(self.name + ".cast_port", "int", 8927, port_limits)
        await setting_service.register(self.name + ".cast_app_id", "string", "938CBF87", {})

    async def start_module(self, context: ModuleContext) -> None:
        cast_port = context.settings["cast_port"]
        cast_app_id = context.settings["cast_app_id"]
        self.clock = RadioClock(get_device_hub().read_clock_offset())
        self.speakers = Speakers(
            self.name, get_device_hub(), self.clock, self.spawn_task, self.handle_speaker_changed
        )
        await self.speakers.start(cast_port)
        self.finder = Finder(self.name, get_device_hub(), self.speakers, self.spawn_task)
        await self.finder.start()
        self.cast_finder = CastFinder(self.name, get_device_hub(), self.speakers, self.spawn_task, cast_app_id)
        await self.cast_finder.start()

    async def stop_module(self) -> None:
        await self.cast_finder.stop()
        await self.finder.stop()
        for radio_id in list(self.outputs_by_radio_id.keys()):
            await self.stop_radio_output(radio_id)
        await self.speakers.close()
        await self.cancel_tasks()
        self.cast_finder = None
        self.finder = None
        self.speakers = None
        self.clock = None

    def list_device_fields(self) -> list[dict[str, Any]]:
        # The output delay is sent to the speaker; None leaves it the one it has
        return [
            {
                "key": "output_delay_ms",
                "type": "int",
                "default": None,
                "required": False,
                "choices": None,
                "minimum": 0,
                "maximum": 5000,
            },
        ]

    async def sync_radio(self, radio_id: int, devices: list[dict[str, Any]], playback: dict[str, Any] | None,
                         context: ModuleContext) -> None:
        if not devices:
            await self.stop_radio_output(radio_id)
            return
        device_keys = []
        for device in devices:
            device_keys.append(device["device_key"])

        # A speaker that comes in this radio leaves any other at once
        for other_id in list(self.outputs_by_radio_id.keys()):
            if other_id != radio_id:
                await self.take_speakers_out(other_id, device_keys)
        for device in devices:
            self.speakers.want_speaker(device["device_key"], device["volume"], device["options"]["output_delay_ms"])
        if radio_id not in self.outputs_by_radio_id:
            self.outputs_by_radio_id[radio_id] = RadioOutput(
                radio_id, get_device_hub(), self.speakers, self.clock, self.spawn_task
            )
        output = self.outputs_by_radio_id[radio_id]
        previous_keys = output.list_speaker_keys()
        await output.apply_state(device_keys, playback)
        for device_key in previous_keys:
            if device_key not in device_keys:
                await self.release_if_unwanted(device_key)

    # endregion

    # region Outputs

    async def stop_radio_output(self, radio_id: int) -> None:
        if radio_id not in self.outputs_by_radio_id:
            return
        output = self.outputs_by_radio_id.pop(radio_id)
        device_keys = output.list_speaker_keys()
        await output.apply_state([], None)
        for device_key in device_keys:
            await self.release_if_unwanted(device_key)

    async def take_speakers_out(self, radio_id: int, device_keys: list[str]) -> None:
        output = self.outputs_by_radio_id[radio_id]
        for device_key in device_keys:
            if output.has_speaker(device_key):
                await output.remove_speaker(device_key)
        if not output.list_speaker_keys():
            await self.stop_radio_output(radio_id)

    async def release_if_unwanted(self, device_key: str) -> None:
        # A speaker that is in no radio any more is disconnected
        for output in self.outputs_by_radio_id.values():
            if output.has_speaker(device_key):
                return
        await self.speakers.release_speaker(device_key)

    async def handle_speaker_changed(self, device_key: str) -> None:
        for output in list(self.outputs_by_radio_id.values()):
            if output.has_speaker(device_key):
                await output.update_speaker(device_key)

    # endregion

    # region Tasks

    def spawn_task(self, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task:
        # Every task of the module is kept here, so none outlives it and none loses what it raises
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.finish_task)
        return task

    def finish_task(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("A task of the module failed", exc_info=error)

    async def cancel_tasks(self) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # endregion
