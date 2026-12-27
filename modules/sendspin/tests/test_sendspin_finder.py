from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
import unittest
from typing import Any

from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceInfo

from ..finder import SERVICE_TYPE
from .sendspin_test_case import SendspinTestCase

MODULE_LOGGER = "ov_radio_loaded_modules.sendspin.sendspin_module"


class TestSendspinFinder(SendspinTestCase):
    # The speakers the finder hears of, as services made up here: nothing is browsed on the network

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.infos_by_name: dict[str, AsyncServiceInfo] = {}
        self.module.finder.load_service_info = self.load_made_up_info

    async def load_made_up_info(self, zeroconf: Any, service_type: str, name: str) -> AsyncServiceInfo:
        return self.infos_by_name[name]

    def make_info(self, instance_name: str, address: str, port: int, properties: dict[str, str]) -> str:
        # A service of a speaker; answers its full name
        name = f"{instance_name}.{SERVICE_TYPE}"
        self.infos_by_name[name] = AsyncServiceInfo(
            SERVICE_TYPE,
            name,
            port=port,
            properties=properties,
            parsed_addresses=[address],
        )
        return name

    async def hear_service(self, name: str, state_change: ServiceStateChange) -> None:
        await self.module.finder.process_service_change(None, SERVICE_TYPE, name, state_change)

    async def test_a_speaker_found_is_reported_with_its_name_and_the_url_it_listens_at(self) -> None:
        properties = {
            "name": "Kitchen speaker",
            "path": "/sendspin",
        }
        name = self.make_info("Living room (2)", "192.0.2.10", 8928, properties)

        await self.hear_service(name, ServiceStateChange.Added)

        self.assertEqual(self.hub.read_found_name(self.module.name, "Living room (2)"), "Kitchen speaker")
        self.assertIsNone(await self.find_device_row_by_key("Living room (2)"))
        self.assertEqual(self.module.finder.urls_by_key, {"Living room (2)": "ws://192.0.2.10:8928/sendspin"})
        self.assertEqual(self.module.speakers.speakers_by_key["Living room (2)"].url, "ws://192.0.2.10:8928/sendspin")

    async def test_a_speaker_that_moves_keeps_its_row_and_the_new_url_is_kept(self) -> None:
        properties = {
            "name": "Kitchen speaker",
            "path": "/sendspin",
        }
        name = self.make_info("kitchen", "192.0.2.10", 8928, properties)
        await self.hear_service(name, ServiceStateChange.Added)
        first_row = await self.save_found_speaker("kitchen")
        moved_properties = {
            "name": "Big kitchen",
            "path": "/other",
        }
        self.make_info("kitchen", "192.0.2.11", 9000, moved_properties)

        await self.hear_service(name, ServiceStateChange.Updated)

        row = await self.find_device_row_by_key("kitchen")
        self.assertEqual(row.id, first_row.id)
        self.assertEqual(row.name, "Big kitchen")
        self.assertEqual(self.module.finder.urls_by_key, {"kitchen": "ws://192.0.2.11:9000/other"})
        self.assertEqual(self.module.speakers.speakers_by_key["kitchen"].url, "ws://192.0.2.11:9000/other")

    async def test_a_speaker_lost_is_reported_lost_and_keeps_its_row(self) -> None:
        properties = {
            "name": "Kitchen speaker",
            "path": "/sendspin",
        }
        name = self.make_info("kitchen", "192.0.2.10", 8928, properties)
        await self.hear_service(name, ServiceStateChange.Added)
        await self.save_found_speaker("kitchen")

        await self.hear_service(name, ServiceStateChange.Removed)

        self.assertFalse(self.hub.is_device_connected(self.module.name, "kitchen"))
        self.assertEqual(self.module.finder.urls_by_key, {})
        self.assertIsNone(self.module.speakers.speakers_by_key["kitchen"].url)
        self.assertIsNotNone(await self.find_device_row_by_key("kitchen"))

    async def test_the_handler_of_the_browser_answers_at_once_and_the_task_does_the_work(self) -> None:
        properties = {
            "name": "Kitchen speaker",
            "path": "/sendspin",
        }
        name = self.make_info("kitchen", "192.0.2.10", 8928, properties)

        self.module.finder.handle_service_change(None, SERVICE_TYPE, name, ServiceStateChange.Added)
        self.assertFalse(self.hub.is_device_connected(self.module.name, "kitchen"))
        await asyncio.gather(*list(self.module.tasks))

        self.assertTrue(self.hub.is_device_connected(self.module.name, "kitchen"))

    async def test_a_record_without_what_it_needs_is_refused_with_why(self) -> None:
        name = self.make_info("kitchen", "192.0.2.10", 8928, {"path": "/sendspin"})

        with self.assertRaisesRegex(ValueError, "has no name"):
            await self.hear_service(name, ServiceStateChange.Added)

        properties = {
            "name": "Kitchen",
            "path": "sendspin",
        }
        name = self.make_info("kitchen", "192.0.2.10", 8928, properties)
        with self.assertRaisesRegex(ValueError, "does not start with a slash"):
            await self.hear_service(name, ServiceStateChange.Added)

        self.assertEqual(self.module.finder.urls_by_key, {})

    async def test_a_task_that_fails_is_logged_with_its_traceback(self) -> None:
        name = self.make_info("kitchen", "192.0.2.10", 8928, {"path": "/sendspin"})

        with self.assertLogs(MODULE_LOGGER, level="ERROR") as logs:
            self.module.finder.handle_service_change(None, SERVICE_TYPE, name, ServiceStateChange.Added)
            await asyncio.gather(*list(self.module.tasks), return_exceptions=True)

        self.assertEqual(len(logs.records), 1)
        self.assertIsNotNone(logs.records[0].exc_info)


if __name__ == "__main__":
    unittest.main()
