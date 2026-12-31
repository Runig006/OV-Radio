import asyncio
from uuid import UUID

from pychromecast.const import CAST_TYPE_GROUP
from pychromecast.discovery import CastBrowser, SimpleCastListener
from pychromecast.models import CastInfo
from zeroconf.asyncio import AsyncZeroconf

from ov_radio.services.radios.device_hub import DeviceHub

from .cast_receiver import CastReceiver
from .speakers import SpawnTask, Speakers


class CastFinder:
    # The browser of the Google Cast devices of the network. It connects to nothing: it tells the DeviceHub of each device
    # it finds or loses, and Speakers the CastReceiver of each one. The device_key of a device is its uuid and its name is
    # its friendly name. Cast groups are skipped: their members are devices of their own. The receivers launch the Cast
    # app whose id the module settings give. pychromecast calls back in a thread of zeroconf, so what it says is handed
    # to the loop

    def __init__(self, module_name: str, device_hub: DeviceHub, speakers: Speakers, spawn_task: SpawnTask,
                 cast_app_id: str) -> None:
        self.module_name = module_name
        self.device_hub = device_hub
        self.speakers = speakers
        self.spawn_task = spawn_task
        self.cast_app_id = cast_app_id
        self.loop: asyncio.AbstractEventLoop | None = None
        self.zeroconf: AsyncZeroconf | None = None
        self.browser: CastBrowser | None = None
        self.receivers_by_key: dict[str, CastReceiver] = {}

    # region Start and stop

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.zeroconf = AsyncZeroconf()
        listener = SimpleCastListener(self.handle_cast_found, self.handle_cast_lost, self.handle_cast_found)
        self.browser = CastBrowser(listener, self.zeroconf.zeroconf)
        await asyncio.to_thread(self.browser.start_discovery)

    async def stop(self) -> None:
        await asyncio.to_thread(self.browser.stop_discovery)
        await self.zeroconf.async_close()
        self.browser = None
        self.zeroconf = None
        self.loop = None

    # endregion

    # region Handlers

    def handle_cast_found(self, uuid: UUID, service: str) -> None:
        # Called in a thread of zeroconf, for a device found and for one that changed
        cast_info = self.browser.devices[uuid]
        if cast_info.cast_type == CAST_TYPE_GROUP:
            return
        self.loop.call_soon_threadsafe(self.spawn_task, self.report_found_cast(cast_info))

    def handle_cast_lost(self, uuid: UUID, service: str, cast_info: CastInfo) -> None:
        # Called in a thread of zeroconf
        self.loop.call_soon_threadsafe(self.spawn_task, self.report_lost_cast(str(uuid)))

    # endregion

    # region Devices

    def is_receiver_current(self, receiver: CastReceiver, cast_info: CastInfo) -> bool:
        # What a change of the record that leaves these alone does not need to reconnect
        if receiver.host != cast_info.host or receiver.port != cast_info.port:
            return False
        return receiver.name == cast_info.friendly_name

    async def report_found_cast(self, cast_info: CastInfo) -> None:
        # A device found, or found again with a new name or address
        device_key = str(cast_info.uuid)
        if device_key in self.receivers_by_key and self.is_receiver_current(self.receivers_by_key[device_key], cast_info):
            return
        if cast_info.friendly_name is None:
            raise ValueError(f"The Cast device {device_key} has no friendly name")
        receiver = CastReceiver(cast_info, self.zeroconf.zeroconf, self.cast_app_id)
        self.receivers_by_key[device_key] = receiver
        self.speakers.set_speaker_cast(device_key, receiver)
        await self.device_hub.report_device(self.module_name, device_key, cast_info.friendly_name)

    async def report_lost_cast(self, device_key: str) -> None:
        if device_key not in self.receivers_by_key:
            return
        del self.receivers_by_key[device_key]
        self.speakers.clear_speaker_cast(device_key)
        await self.device_hub.report_device_lost(self.module_name, device_key)

    # endregion
