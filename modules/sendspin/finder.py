from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from ov_radio.services.radios.device_hub import DeviceHub

from .speakers import SpawnTask, Speakers

SERVICE_TYPE = "_sendspin._tcp.local."

# Milliseconds a speaker has to answer when its record is not in the cache
REQUEST_TIMEOUT_MS = 3000


class Finder:
    # The browser of the Sendspin speakers of the network, _sendspin._tcp.local. It connects to nothing: it tells the
    # DeviceHub of each speaker it finds or loses, and Speakers where each one listens. The device_key of a speaker is the
    # instance name of its service without the type; its name and the path of its url are in the TXT record. It keeps the
    # url of each speaker, which can change while the speaker stays

    def __init__(self, module_name: str, device_hub: DeviceHub, speakers: Speakers, spawn_task: SpawnTask) -> None:
        self.module_name = module_name
        self.device_hub = device_hub
        self.speakers = speakers
        self.spawn_task = spawn_task
        self.zeroconf: AsyncZeroconf | None = None
        self.browser: AsyncServiceBrowser | None = None
        self.urls_by_key: dict[str, str] = {}

    # region Start and stop

    async def start(self) -> None:
        self.zeroconf = AsyncZeroconf()
        self.browser = AsyncServiceBrowser(self.zeroconf.zeroconf, SERVICE_TYPE, handlers=[self.handle_service_change])

    async def stop(self) -> None:
        await self.browser.async_cancel()
        await self.zeroconf.async_close()
        self.browser = None
        self.zeroconf = None

    # endregion

    # region Handlers

    def handle_service_change(self, zeroconf: Zeroconf, service_type: str, name: str,
                              state_change: ServiceStateChange) -> None:
        # Called by the browser in the thread of the loop; what needs an answer from the network goes in a task
        self.spawn_task(self.process_service_change(zeroconf, service_type, name, state_change))

    async def process_service_change(self, zeroconf: Zeroconf, service_type: str, name: str,
                                     state_change: ServiceStateChange) -> None:
        device_key = self.read_device_key(name)
        if state_change is ServiceStateChange.Removed:
            await self.report_lost_speaker(device_key)
            return
        info = await self.load_service_info(zeroconf, service_type, name)
        await self.report_found_speaker(device_key, info)

    async def load_service_info(self, zeroconf: Zeroconf, service_type: str, name: str) -> AsyncServiceInfo:
        info = AsyncServiceInfo(service_type, name)
        if not info.load_from_cache(zeroconf):
            if not await info.async_request(zeroconf, REQUEST_TIMEOUT_MS):
                raise LookupError(f"The speaker {name} did not give its record")
        return info

    # endregion

    # region Speakers

    def read_device_key(self, name: str) -> str:
        suffix = f".{SERVICE_TYPE}"
        if not name.endswith(suffix):
            raise ValueError(f"The service {name} is not of the type {SERVICE_TYPE}")
        return name.removesuffix(suffix)

    def read_text_value(self, info: AsyncServiceInfo, key: str) -> str:
        value = info.properties.get(key.encode())
        if value is None:
            raise ValueError(f"The record of the speaker {info.name} has no {key}")
        return value.decode()

    def build_url(self, info: AsyncServiceInfo) -> str:
        addresses = info.parsed_addresses(IPVersion.V4Only)
        if not addresses:
            raise ValueError(f"The record of the speaker {info.name} has no IPv4 address")
        if info.port is None:
            raise ValueError(f"The record of the speaker {info.name} has no port")
        path = self.read_text_value(info, "path")
        if not path.startswith("/"):
            raise ValueError(f"The path {path} of the speaker {info.name} does not start with a slash")
        return f"ws://{addresses[0]}:{info.port}{path}"

    async def report_found_speaker(self, device_key: str, info: AsyncServiceInfo) -> None:
        # A speaker found, or found again with a new name or url
        name = self.read_text_value(info, "name")
        url = self.build_url(info)
        self.urls_by_key[device_key] = url
        self.speakers.set_speaker_url(device_key, url)
        await self.device_hub.report_device(self.module_name, device_key, name)

    async def report_lost_speaker(self, device_key: str) -> None:
        if device_key not in self.urls_by_key:
            return
        del self.urls_by_key[device_key]
        self.speakers.clear_speaker_url(device_key)
        await self.device_hub.report_device_lost(self.module_name, device_key)

    # endregion
