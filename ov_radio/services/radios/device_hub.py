import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import StrEnum
from functools import lru_cache
from operator import itemgetter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.sessions import session_factory
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.device import Device
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.device_service import DeviceService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.ws.ws_hub import get_ws_hub

logger = logging.getLogger(__name__)

# What reads the state of some radios with a session: RadioPlayer.find_states
FindStates = Callable[[AsyncSession, list[int]], Awaitable[list[dict[str, Any]]]]


class DeviceState(StrEnum):
    # What a module says of one of its speakers; no state at all is None, when the module says nothing of it
    CONNECTING = "connecting"
    READY = "ready"
    PLAYING = "playing"
    BUSY = "busy"
    MUTED = "muted"


class DeviceHub:
    # The link between the radios and the modules with the output capability. A module finds its speakers by itself and
    # reports them here, where they are only in memory while they are connected. A user saves the ones to use, which gives
    # them a row in the table devices, and puts them in a radio; one that is not saved is left alone. This is also the
    # only door of those modules to the radios: what a radio sounds and its clock are asked here. When what a radio sounds or
    # the speakers of a radio change, the radio is woken and every running module with speakers in it is told, in
    # sync_radio, the whole state that radio wants. Everything runs in the thread of the loop, and the syncs run one after
    # another in the order the radios were woken, so a speaker that moves from a radio to another is out of the first one
    # before it is in the second

    def __init__(self) -> None:
        # The speakers connected now, saved or not: their name by (module name, device key)
        self.found_names: dict[tuple[str, str], str] = {}

        # The last state each module said of its speakers, by (module name, device key): it can come before the speaker is
        # found, and it is never stored
        self.device_states: dict[tuple[str, str], DeviceState] = {}

        # The radios that wait for their sync, in the order they were woken, and the task that syncs them one by one
        self.waiting_radio_ids: list[int] = []
        self.runner_task: asyncio.Task | None = None

        # The names of the modules that had speakers in each radio at its last sync: when a radio has none of them now,
        # they are told to stop
        self.synced_module_names: dict[int, list[str]] = {}

        # One save of a reported speaker at a time, so the last thing it said is what stays
        self.report_lock = asyncio.Lock()

        # What reads the state of the radios, and the seconds from the monotonic clock to the time their moments are in;
        # they are given when the app starts, because RadioPlayer imports this module
        self.find_states: FindStates | None = None
        self.clock_offset: float | None = None

    def set_state_reader(self, find_states: FindStates, clock_offset: float) -> None:
        self.find_states = find_states
        self.clock_offset = clock_offset

    # region For the modules

    async def report_device(self, module_name: str, device_key: str, name: str) -> None:
        # A speaker the module found, or found again, maybe with a new name, which a saved one takes too
        key = (module_name, device_key)
        old_name = self.found_names.get(key)
        self.found_names[key] = name
        async with self.report_lock:
            async with session_factory() as session:
                service = DeviceService(session)
                device = await service.find_device(module_name, device_key)
                if device is not None and device.name != name:
                    item = {
                        "id": device.id,
                        "name": name,
                    }
                    device = (await service.save([item]))[0]
        if old_name == name:
            return
        self.publish_device(device)
        if old_name is None and device is not None and device.radio_id is not None:
            self.wake_radio(device.radio_id)

    async def report_device_lost(self, module_name: str, device_key: str) -> None:
        # A saved speaker keeps its row and its radio, and sounds again when it is back; one that is not saved is forgotten
        key = (module_name, device_key)
        if key in self.device_states:
            del self.device_states[key]
        if key not in self.found_names:
            return
        del self.found_names[key]
        async with session_factory() as session:
            device = await DeviceService(session).find_device(module_name, device_key)
        self.publish_device(device)
        if device is not None and device.radio_id is not None:
            self.wake_radio(device.radio_id)

    async def report_device_state(self, module_name: str, device_key: str, state: DeviceState | None) -> None:
        # The state a speaker has, or None when the module says nothing of it any more. It is kept before the first await,
        # so the reports stay in the order they were made, and it never wakes a radio
        key = (module_name, device_key)
        old_state = self.device_states.get(key)
        if old_state == state:
            return
        if state is None:
            del self.device_states[key]
        else:
            self.device_states[key] = state
        async with session_factory() as session:
            device = await DeviceService(session).find_device(module_name, device_key)
        self.publish_device(device)

    async def report_volume(self, module_name: str, device_key: str, volume: int) -> None:
        # The speaker said its volume: it is saved when it is another one, and nothing is sent back to the module. One
        # that has no row was deleted while it was saying it
        async with self.report_lock:
            async with session_factory() as session:
                service = DeviceService(session)
                device = await service.find_device(module_name, device_key)
                if device is None or device.volume == volume:
                    return
                item = {
                    "id": device.id,
                    "volume": volume,
                }
                await service.save([item])

    def publish_device(self, device: Device | None) -> None:
        # One that is not saved has no id to tell: the front reads the lists again with any message of the kind
        saved_ids = []
        if device is not None:
            saved_ids.append(device.id)
        get_ws_hub().publish_change("devices", saved_ids, [])

    async def read_radio_state(self, radio_id: int) -> dict[str, Any]:
        # What the radio sounds now, as in sync_radio
        async with session_factory() as session:
            return await self.find_radio_state(session, radio_id)

    def read_clock_offset(self) -> float:
        # Seconds that turn the monotonic clock into the time of the moments of the radios; it never changes
        if self.clock_offset is None:
            raise RuntimeError("The device hub does not know the clock of the radios: the app did not give it")
        return self.clock_offset

    # endregion

    # region The speakers found now

    def is_device_connected(self, module_name: str, device_key: str) -> bool:
        return (module_name, device_key) in self.found_names

    def list_found_devices(self, module_name: str) -> list[dict[str, Any]]:
        # The speakers of a module that are connected now, saved or not, by name
        found = []
        for key, name in sorted(self.found_names.items(), key=itemgetter(1)):
            if key[0] == module_name:
                entry = {
                    "module": module_name,
                    "device_key": key[1],
                    "name": name,
                }
                found.append(entry)
        return found

    def read_device_state(self, module_name: str, device_key: str) -> DeviceState | None:
        return self.device_states.get((module_name, device_key))

    def read_found_name(self, module_name: str, device_key: str) -> str:
        key = (module_name, device_key)
        if key not in self.found_names:
            raise NotFoundError(f"The module {module_name} does not find the device {device_key} now")
        return self.found_names[key]

    def forget_module(self, module_name: str) -> None:
        # The module is switched off: its speakers are not connected any more, and the radios it was syncing look again
        lost_keys = []
        for key in self.found_names:
            if key[0] == module_name:
                lost_keys.append(key)
        for key in lost_keys:
            del self.found_names[key]
        stale_state_keys = []
        for key in self.device_states:
            if key[0] == module_name:
                stale_state_keys.append(key)
        for key in stale_state_keys:
            del self.device_states[key]
        if lost_keys or stale_state_keys:
            get_ws_hub().publish_change("devices", [], [])
        for radio_id, module_names in list(self.synced_module_names.items()):
            if module_name in module_names:
                self.wake_radio(radio_id)

    # endregion

    # region The sync of the radios

    def wake_radio(self, radio_id: int) -> None:
        # Never raises and returns at once. A radio that waits already goes to the back of the line: what it syncs is read
        # when its turn comes, and a radio woken while it runs waits for one more run, so the last state always wins
        if radio_id in self.waiting_radio_ids:
            self.waiting_radio_ids.remove(radio_id)
        self.waiting_radio_ids.append(radio_id)
        if self.runner_task is None:
            self.runner_task = asyncio.create_task(self.run_waiting_radios())

    def cancel_sync(self) -> None:
        # The shutdown of the app
        self.waiting_radio_ids.clear()
        if self.runner_task is not None:
            self.runner_task.cancel()

    async def run_waiting_radios(self) -> None:
        try:
            while self.waiting_radio_ids:
                radio_id = self.waiting_radio_ids.pop(0)
                await self.sync_radio_safely(radio_id)
        finally:
            self.runner_task = None

    async def sync_radio_safely(self, radio_id: int) -> None:
        try:
            await self.sync_radio_devices(radio_id)
        except Exception:
            logger.exception("The speakers of the radio %s could not be synced", radio_id)

    async def sync_radio_devices(self, radio_id: int) -> None:
        # With nothing connected and no module that had speakers in the radio there is nothing to read
        previous_names = self.synced_module_names.get(radio_id, [])
        if not self.found_names and not previous_names:
            return
        async with session_factory() as session:
            devices = await DeviceService(session).find_radio_devices(radio_id)
            devices_by_module = self.group_connected_devices(devices)
            module_names = list(devices_by_module.keys())
            for module_name in previous_names:
                if module_name not in module_names:
                    module_names.append(module_name)
            if not module_names:
                return
            playback = await self.read_playback(session, radio_id, len(devices_by_module) > 0)

        # The session is closed: no lock of the database is held while the modules answer
        for module_name in module_names:
            module_devices = []
            if module_name in devices_by_module:
                module_devices = devices_by_module[module_name]
            await self.sync_module_radio(module_name, radio_id, module_devices, playback)
        if devices_by_module:
            self.synced_module_names[radio_id] = list(devices_by_module.keys())
        else:
            del self.synced_module_names[radio_id]

    def group_connected_devices(self, devices: list[Device]) -> dict[str, list[dict[str, Any]]]:
        # The speakers of a radio that are connected now, by module, as the modules get them
        devices_by_module: dict[str, list[dict[str, Any]]] = {}
        fields_by_module: dict[str, list[dict[str, Any]]] = {}
        for device in devices:
            if self.is_device_connected(device.module, device.device_key):
                if device.module not in devices_by_module:
                    devices_by_module[device.module] = []
                    fields_by_module[device.module] = get_module_registry().find_module(device.module).list_device_fields()
                entry = {
                    "device_key": device.device_key,
                    "volume": device.volume,
                    "options": self.build_device_options(device, fields_by_module[device.module]),
                }
                devices_by_module[device.module].append(entry)
        return devices_by_module

    def build_device_options(self, device: Device, fields: list[dict[str, Any]]) -> dict[str, Any]:
        # Every declared key, with what the user saved or else the default of the field; a saved key that is not declared
        # any more is left out
        options = {}
        for field in fields:
            key = field["key"]
            if device.options.get(key) is None:
                options[key] = field["default"]
            else:
                options[key] = device.options[key]
        return options

    async def read_playback(self, session: AsyncSession, radio_id: int, has_devices: bool) -> dict[str, Any] | None:
        # None when the radio is gone: a radio with speakers cannot be gone, so only a stop has to look for it
        if not has_devices:
            if not await RadioService(session).find_plain_by_ids([radio_id]):
                return None
        return await self.find_radio_state(session, radio_id)

    async def find_radio_state(self, session: AsyncSession, radio_id: int) -> dict[str, Any]:
        if self.find_states is None:
            raise RuntimeError("The device hub cannot read the state of a radio: the app did not give it the reader")
        answers = await self.find_states(session, [radio_id])
        return answers[0]

    async def sync_module_radio(self, module_name: str, radio_id: int, devices: list[dict[str, Any]],
                                playback: dict[str, Any] | None) -> None:
        # A module that is off is not asked. One that raises is logged and touches neither the radio nor the other modules
        module = get_module_registry().find_running_module_with(module_name, ModuleCapability.OUTPUT)
        if module is None:
            return
        try:
            async with session_factory() as session:
                context = await ModuleContextBuilder(session).build_context(module, CallPurpose.META, None, None)
                await module.sync_radio(radio_id, devices, playback, context)
        except Exception:
            logger.exception("The module %s could not sync the radio %s", module_name, radio_id)

    # endregion


@lru_cache
def get_device_hub() -> DeviceHub:
    # Process-wide hub
    return DeviceHub()
