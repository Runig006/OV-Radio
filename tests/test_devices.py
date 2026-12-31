from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import asyncio
import logging
import unittest
from typing import Any

from ov_radio.controllers.http.system.module_controller import ModuleController
from ov_radio.database.sessions import session_factory
from ov_radio.models.device import Device
from ov_radio.models.user import Permission
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.device_service import DeviceService
from ov_radio.services.radios.device_hub import DeviceState, get_device_hub
from ov_radio.services.radios.radio_player import get_radio_player
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import create_song, save_song_values
from ov_radio.testing.http_test_case import HttpTestCase

MODULE_NAME = "fakespeakers"
OTHER_MODULE_NAME = "otherspeakers"
OPTIONS_MODULE_NAME = "optionspeakers"
BAD_MODULE_NAME = "badspeakers"
BROKEN_MODULE_NAME = "brokenspeakers"
GONE_MODULE_NAME = "gonespeakers"
HUB_LOGGER = "ov_radio.services.radios.device_hub"
WAIT_SECONDS = 5


def build_devices_message(saved_ids: list[int]) -> dict[str, Any]:
    return {
        "kind": "devices",
        "saved": saved_ids,
        "deleted": [],
    }


def build_save_item(device_id: int, **values: Any) -> dict[str, Any]:
    item = {"id": device_id}
    item.update(values)
    return item


def build_field(key: str, field_type: str, default: Any, required: bool = False, choices: list[str] | None = None,
                minimum: float | None = None, maximum: float | None = None) -> dict[str, Any]:
    return {
        "key": key,
        "type": field_type,
        "default": default,
        "required": required,
        "choices": choices,
        "minimum": minimum,
        "maximum": maximum,
    }


def build_default_options(**changes: Any) -> dict[str, Any]:
    # The options of the speakers of FakeOptionsModule while nothing is saved
    options = {
        "output_delay_ms": None,
        "mode": "stereo",
        "boost": False,
        "gain": 1.0,
        "channel": 1,
    }
    options.update(changes)
    return options


class FakeOutputModule(Module):
    # A module with speakers that finds none by itself: the test reports them. Every sync is kept, and it can be held
    # at a gate, or made to raise
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.events: list[tuple[str, int]] = []
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.entered = asyncio.Event()

    async def sync_radio(self, radio_id: int, devices: list[dict[str, Any]], playback: dict[str, Any] | None,
                         context: ModuleContext) -> None:
        call = {
            "radio_id": radio_id,
            "devices": devices,
            "playback": playback,
        }
        self.calls.append(call)
        self.events.append(("start", radio_id))
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        await asyncio.sleep(0)
        self.events.append(("end", radio_id))
        if self.error is not None:
            raise self.error

    def list_device_fields(self) -> list[dict[str, Any]]:
        return [build_field("output_delay_ms", "int", None, minimum=0, maximum=5000)]

    def list_keys(self) -> list[tuple[int, list[str]]]:
        # What each sync said: the radio and the keys of its speakers, in order
        keys = []
        for call in self.calls:
            device_keys = []
            for device in call["devices"]:
                device_keys.append(device["device_key"])
            keys.append((call["radio_id"], device_keys))
        return keys


class FakeOptionsModule(FakeOutputModule):
    # A module whose speakers have one option of each type, a select, a limit and a required one; a test can change them
    def __init__(self) -> None:
        super().__init__()
        self.fields = [
            build_field("output_delay_ms", "int", None, minimum=0, maximum=5000),
            build_field("mode", "string", "stereo", choices=["stereo", "mono"]),
            build_field("boost", "bool", False),
            build_field("gain", "float", 1.0, minimum=0.0, maximum=2.0),
            build_field("channel", "int", 1, required=True, minimum=1, maximum=8),
        ]

    def list_device_fields(self) -> list[dict[str, Any]]:
        return self.fields


class FakeBadFieldsModule(FakeOutputModule):
    # A module that declares a field of a type that is none of the four
    def list_device_fields(self) -> list[dict[str, Any]]:
        return [build_field("color", "list", None)]


class TestDevices(HttpTestCase):
    # The speakers of the modules with the output capability: the table, the hub that syncs the radios with them and the
    # routes of the settings

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        get_radio_player.cache_clear()
        get_device_hub.cache_clear()
        self.addCleanup(get_radio_player.cache_clear)
        self.addCleanup(get_device_hub.cache_clear)
        self.player = get_radio_player()
        self.hub = get_device_hub()
        self.hub.set_state_reader(self.player.find_states, self.player.clock_offset)
        self.addCleanup(self.hub.cancel_sync)
        self.addCleanup(self.player.cancel_timers)

        self.module = FakeOutputModule()
        self.loaded = self.add_module(MODULE_NAME, self.module)
        self.loaded.is_running = True
        admin_permissions = [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD, Permission.SETTINGS_MANAGE]
        self.admin_id = await self.create_user("admin", admin_permissions)
        self.listener_id = await self.create_user("listener", [Permission.LIBRARY_VIEW])
        self.song_id = await create_song("Alpha")
        values = {
            "duration": 100,
            "size": 4000,
            "file": "local://alpha.opus",
        }
        await save_song_values(self.song_id, values)
        self.queue = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, self.queue)
        await self.log_in("admin")

    async def asyncTearDown(self) -> None:
        # Nothing may run against the database when it is closed
        if self.module.gate is not None:
            self.module.gate.set()
        await self.wait_for_sync()
        await super().asyncTearDown()

    # region Helpers

    async def wait_for_sync(self) -> None:
        while self.hub.runner_task is not None:
            await asyncio.wait([self.hub.runner_task], timeout=WAIT_SECONDS)

    async def make_radio(self, name: str) -> int:
        # With the song
        response = await self.client.post("/radios/save", json=[{"name": name}])
        self.assertEqual(response.status_code, 200, msg=response.text)
        radio_id = response.json()[0]["id"]
        body = {
            "id": radio_id,
            "filter": {
                "filters": {
                    "ids": [self.song_id],
                },
            },
        }
        response = await self.client.post("/radios/songs/add", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return radio_id

    async def report(self, key: str, name: str | None = None, module_name: str = MODULE_NAME) -> int:
        # The module finds a speaker and the user saves it; answers its id
        if name is None:
            name = "Speaker " + key
        await self.hub.report_device(module_name, key, name)
        response = await self.save_devices([self.build_new_item(key, module_name)])
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]["id"]

    def build_new_item(self, key: str, module_name: str = MODULE_NAME, **values: Any) -> dict[str, Any]:
        item = {
            "module": module_name,
            "device_key": key,
        }
        item.update(values)
        return item

    async def list_found(self, module_name: str = MODULE_NAME) -> list[tuple[str, str]]:
        # The key and the name of each speaker that is found and not saved
        response = await self.client.request("QUERY", "/devices/found", json={"module": module_name})
        self.assertEqual(response.status_code, 200, msg=response.text)
        found = []
        for entry in response.json():
            self.assertEqual(entry["module"], module_name)
            found.append((entry["device_key"], entry["name"]))
        return found

    async def count_devices(self) -> int:
        async with session_factory() as session:
            return await DeviceService(session).repository.count_by_conditions([])

    async def find_device(self, key: str, module_name: str = MODULE_NAME) -> Device:
        async with session_factory() as session:
            device = await DeviceService(session).find_device(module_name, key)
        self.assertIsNotNone(device, msg=f"{key} is not in the table")
        return device

    async def save_devices(self, items: list[dict[str, Any]]) -> Any:
        return await self.client.post("/devices/save", json=items)

    async def put_in_radio(self, device_id: int, radio_id: int, **extra: Any) -> None:
        # The sync that follows is waited for
        item = {
            "id": device_id,
            "radio_id": radio_id,
        }
        item.update(extra)
        response = await self.save_devices([item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()

    async def play_song(self, radio_id: int) -> Any:
        body = {"id": radio_id}
        body["song_id"] = self.song_id
        return await self.client.post("/radios/playback/play", json=body)

    async def list_devices(self, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        body = {
            "filter": {
                "filters": filters,
            },
        }
        response = await self.client.request("QUERY", "/devices/list", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()["items"]

    def add_options_module(self) -> FakeOptionsModule:
        module = FakeOptionsModule()
        loaded = self.add_module(OPTIONS_MODULE_NAME, module)
        loaded.is_running = True
        return module

    def drain_devices(self) -> list[dict[str, Any]]:
        messages = []
        while not self.queue.empty():
            message = self.queue.get_nowait()
            if message["kind"] == "devices":
                messages.append(message)
        return messages

    # endregion

    # region Found

    async def test_a_speaker_found_and_not_saved_has_no_row_and_is_gone_when_it_is_lost(self) -> None:
        radio_id = await self.make_radio("Mix")
        await self.hub.report_device(MODULE_NAME, "k2", "Kitchen")
        await self.hub.report_device(MODULE_NAME, "k1", "Office")
        self.assertEqual(self.drain_devices(), [build_devices_message([]), build_devices_message([])])
        self.hub.wake_radio(radio_id)
        await self.wait_for_sync()

        self.assertEqual(await self.list_found(), [("k2", "Kitchen"), ("k1", "Office")])
        self.assertEqual(await self.list_found(OTHER_MODULE_NAME), [])
        self.assertEqual(await self.count_devices(), 0)
        self.assertEqual(self.module.calls, [])

        # A new name is told, and the same one again is not
        await self.hub.report_device(MODULE_NAME, "k1", "Attic")
        await self.hub.report_device(MODULE_NAME, "k1", "Attic")
        self.assertEqual(self.drain_devices(), [build_devices_message([])])
        self.assertEqual(await self.list_found(), [("k1", "Attic"), ("k2", "Kitchen")])

        await self.hub.report_device_lost(MODULE_NAME, "k1")
        self.assertEqual(self.drain_devices(), [build_devices_message([])])
        self.assertEqual(await self.list_found(), [("k2", "Kitchen")])
        self.assertEqual(await self.count_devices(), 0)

    async def test_a_saved_speaker_has_the_name_it_gives_itself_and_is_not_in_the_found_ones(self) -> None:
        await self.hub.report_device(MODULE_NAME, "k1", "Kitchen")
        await self.hub.report_device(MODULE_NAME, "k2", "Office")
        response = await self.save_devices([self.build_new_item("k1")])
        self.assertEqual(response.status_code, 200, msg=response.text)

        device = await self.find_device("k1")
        self.assertEqual(response.json()[0]["id"], device.id)
        self.assertTrue(response.json()[0]["is_connected"])
        self.assertEqual(device.name, "Kitchen")
        self.assertIsNone(device.radio_id)
        self.assertIsNone(device.volume)
        self.assertIsNone(device.label)
        self.assertEqual(device.options, {})
        self.assertEqual(await self.list_found(), [("k2", "Office")])
        await self.wait_for_sync()
        self.assertEqual(self.module.calls, [])

        # Saved twice it is still one row
        response = await self.save_devices([self.build_new_item("k1")])
        self.assertEqual(response.status_code, 409, msg=response.text)
        self.assertEqual(await self.count_devices(), 1)

    async def test_a_speaker_can_be_saved_in_a_radio_at_once(self) -> None:
        radio_id = await self.make_radio("Mix")
        await self.hub.report_device(MODULE_NAME, "k1", "Kitchen")
        response = await self.save_devices([self.build_new_item("k1", radio_id=radio_id, volume=15)])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()
        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"])])
        self.assertEqual(self.module.calls[0]["devices"][0]["volume"], 15)

    async def test_a_speaker_found_again_keeps_its_row_and_only_a_new_name_is_saved(self) -> None:
        first_id = await self.report("k1", "Kitchen")
        self.drain_devices()
        await self.hub.report_device(MODULE_NAME, "k1", "Kitchen")
        self.assertEqual(self.drain_devices(), [])

        await self.hub.report_device(MODULE_NAME, "k1", "Big kitchen")
        device = await self.find_device("k1")
        self.assertEqual(device.id, first_id)
        self.assertEqual(device.name, "Big kitchen")
        self.assertEqual(await self.count_devices(), 1)

    async def test_the_same_key_of_two_modules_is_two_speakers(self) -> None:
        other = FakeOutputModule()
        self.add_module(OTHER_MODULE_NAME, other)
        first_id = await self.report("k1")
        second_id = await self.report("k1", module_name=OTHER_MODULE_NAME)
        self.assertNotEqual(first_id, second_id)

        rows = await self.list_devices({"module": OTHER_MODULE_NAME})
        self.assertEqual([row["id"] for row in rows], [second_id])

    async def test_the_connection_is_told_to_the_front_and_never_stored(self) -> None:
        device_id = await self.report("k1")
        messages = self.drain_devices()
        self.assertIn(build_devices_message([device_id]), messages)

        rows = await self.list_devices()
        self.assertTrue(rows[0]["is_connected"])
        await self.hub.report_device_lost(MODULE_NAME, "k1")
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id])])
        rows = await self.list_devices()
        self.assertFalse(rows[0]["is_connected"])

    # endregion

    # region Sync

    async def test_a_speaker_put_in_a_radio_gets_the_state_of_the_radio(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id, volume=40, options={"output_delay_ms": 150})

        self.assertEqual(len(self.module.calls), 1)
        call = self.module.calls[0]
        self.assertEqual(call["radio_id"], radio_id)
        expected = {
            "device_key": "k1",
            "volume": 40,
            "options": {"output_delay_ms": 150},
        }
        self.assertEqual(call["devices"], [expected])
        self.assertEqual(call["playback"]["radio_id"], radio_id)
        self.assertEqual(call["playback"]["song_id"], self.song_id)
        self.assertTrue(call["playback"]["is_paused"])

    async def test_what_the_radio_sounds_is_sent_again_at_every_change(self) -> None:
        radio_id = await self.make_radio("Mix")
        await self.put_in_radio(await self.report("k1"), radio_id)

        response = await self.play_song(radio_id)
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()
        self.assertEqual(len(self.module.calls), 2)
        self.assertFalse(self.module.calls[1]["playback"]["is_paused"])

        response = await self.client.post("/radios/playback/pause", json={"id": radio_id})
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()
        self.assertEqual(len(self.module.calls), 3)
        self.assertTrue(self.module.calls[2]["playback"]["is_paused"])

    async def test_the_speakers_of_a_radio_come_in_one_call_and_the_ones_not_connected_do_not(self) -> None:
        radio_id = await self.make_radio("Mix")
        first_id = await self.report("k1")
        second_id = await self.report("k2")
        third_id = await self.report("k3")
        await self.put_in_radio(first_id, radio_id)
        await self.put_in_radio(second_id, radio_id)
        await self.hub.report_device_lost(MODULE_NAME, "k3")
        await self.put_in_radio(third_id, radio_id)

        self.assertEqual(self.module.list_keys(), [
            (radio_id, ["k1"]),
            (radio_id, ["k1", "k2"]),
            (radio_id, ["k1", "k2"]),
        ])

    async def test_two_modules_in_a_radio_are_each_told_their_own_speakers_once(self) -> None:
        other = FakeOutputModule()
        other_loaded = self.add_module(OTHER_MODULE_NAME, other)
        other_loaded.is_running = True
        radio_id = await self.make_radio("Mix")
        first_id = await self.report("k1")
        second_id = await self.report("k2", module_name=OTHER_MODULE_NAME)
        await self.put_in_radio(first_id, radio_id)
        await self.put_in_radio(second_id, radio_id)

        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, ["k1"])])
        self.assertEqual(other.list_keys(), [(radio_id, ["k2"])])

    async def test_a_deleted_speaker_stops_and_is_found_again_with_nothing_of_what_it_had(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id, volume=40)

        response = await self.client.request("DELETE", "/devices/delete", json={"ids": [device_id]})
        self.assertEqual(response.status_code, 204, msg=response.text)
        await self.wait_for_sync()

        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, [])])
        self.assertIsNotNone(self.module.calls[1]["playback"])
        self.assertEqual(await self.count_devices(), 0)
        self.assertEqual(await self.list_found(), [("k1", "Speaker k1")])

        # What it was still saying when it was deleted makes no row
        await self.hub.report_volume(MODULE_NAME, "k1", 70)
        self.assertEqual(await self.count_devices(), 0)

        response = await self.save_devices([self.build_new_item("k1")])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertIsNone(response.json()[0]["radio_id"])
        self.assertIsNone(response.json()[0]["volume"])

    async def test_a_speaker_that_moves_is_out_of_the_first_radio_before_it_is_in_the_second(self) -> None:
        first_radio_id = await self.make_radio("First")
        second_radio_id = await self.make_radio("Second")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, first_radio_id)
        self.module.events.clear()

        await self.put_in_radio(device_id, second_radio_id)

        self.assertEqual(self.module.list_keys()[1:], [(first_radio_id, []), (second_radio_id, ["k1"])])
        expected = [
            ("start", first_radio_id),
            ("end", first_radio_id),
            ("start", second_radio_id),
            ("end", second_radio_id),
        ]
        self.assertEqual(self.module.events, expected)

    async def test_a_speaker_lost_and_back_keeps_its_radio(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)

        await self.hub.report_device_lost(MODULE_NAME, "k1")
        await self.wait_for_sync()
        device = await self.find_device("k1")
        self.assertEqual(device.radio_id, radio_id)
        self.assertFalse(self.hub.is_device_connected(MODULE_NAME, "k1"))
        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, [])])

        await self.hub.report_device(MODULE_NAME, "k1", "Speaker k1")
        await self.wait_for_sync()
        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, []), (radio_id, ["k1"])])

    async def test_a_module_that_has_no_speakers_in_the_radio_now_but_had_gets_one_stop_and_no_more(self) -> None:
        radio_id = await self.make_radio("Mix")
        await self.put_in_radio(await self.report("k1"), radio_id)
        await self.hub.report_device_lost(MODULE_NAME, "k1")
        await self.wait_for_sync()
        self.hub.wake_radio(radio_id)
        await self.wait_for_sync()

        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, [])])

    async def test_a_radio_with_no_speakers_now_nor_before_reads_nothing(self) -> None:
        radio_id = await self.make_radio("Mix")
        await self.report("k1")

        async def fail_to_read(session: Any, radio_ids: list[int]) -> list[dict[str, Any]]:
            raise AssertionError("The state of a radio without speakers was read")

        self.hub.set_state_reader(fail_to_read, self.player.clock_offset)
        with self.assertNoLogs(HUB_LOGGER, level=logging.ERROR):
            self.hub.wake_radio(radio_id)
            await self.wait_for_sync()
        self.assertEqual(self.module.calls, [])

    async def test_the_volume_and_the_options_come_with_the_speaker_and_the_ones_not_known_come_as_none(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)
        self.assertIsNone(self.module.calls[0]["devices"][0]["volume"])
        self.assertEqual(self.module.calls[0]["devices"][0]["options"], {"output_delay_ms": None})

        response = await self.save_devices([build_save_item(device_id, volume=0, options={"output_delay_ms": 5000})])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()
        expected = {
            "device_key": "k1",
            "volume": 0,
            "options": {"output_delay_ms": 5000},
        }
        self.assertEqual(self.module.calls[1]["devices"], [expected])

        response = await self.save_devices([build_save_item(device_id, options={"output_delay_ms": None})])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.wait_for_sync()
        self.assertEqual(self.module.calls[2]["devices"][0]["options"], {"output_delay_ms": None})

    # endregion

    # region Modules that fail, are slow or are off

    async def test_a_module_that_raises_is_logged_and_touches_neither_the_playback_nor_the_other_modules(self) -> None:
        other = FakeOutputModule()
        other_loaded = self.add_module(OTHER_MODULE_NAME, other)
        other_loaded.is_running = True
        radio_id = await self.make_radio("Mix")
        first_id = await self.report("k1")
        second_id = await self.report("k2", module_name=OTHER_MODULE_NAME)
        await self.put_in_radio(first_id, radio_id)
        self.module.error = RuntimeError("The speaker said no")

        with self.assertLogs(HUB_LOGGER, level=logging.ERROR) as logs:
            await self.put_in_radio(second_id, radio_id)
            response = await self.play_song(radio_id)
            self.assertEqual(response.status_code, 200, msg=response.text)
            await self.wait_for_sync()

        self.assertIn("could not sync the radio", logs.output[0])
        self.assertIn("The speaker said no", logs.output[0])
        self.assertEqual(other.list_keys(), [(radio_id, ["k2"]), (radio_id, ["k2"])])
        self.assertFalse((await self.read_playback(radio_id))["is_paused"])

    async def read_playback(self, radio_id: int) -> dict[str, Any]:
        response = await self.client.request("QUERY", "/radios/playback", json={"ids": [radio_id]})
        self.assertEqual(response.status_code, 200, msg=response.text)
        return response.json()[0]

    async def test_a_slow_module_does_not_hold_the_play_and_pause_of_the_radio(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        self.module.gate = asyncio.Event()
        item = {
            "id": device_id,
            "radio_id": radio_id,
        }
        response = await self.save_devices([item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await asyncio.wait_for(self.module.entered.wait(), WAIT_SECONDS)

        play = await asyncio.wait_for(self.play_song(radio_id), WAIT_SECONDS)
        self.assertEqual(play.status_code, 200, msg=play.text)
        self.assertFalse(play.json()["is_paused"])
        pause = await asyncio.wait_for(self.client.post("/radios/playback/pause", json={"id": radio_id}), WAIT_SECONDS)
        self.assertEqual(pause.status_code, 200, msg=pause.text)
        self.assertTrue(pause.json()["is_paused"])

        self.module.gate.set()
        await self.wait_for_sync()
        self.assertTrue(self.module.calls[-1]["playback"]["is_paused"])

    async def test_wakes_during_a_run_make_exactly_one_more(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        self.module.gate = asyncio.Event()
        item = {
            "id": device_id,
            "radio_id": radio_id,
        }
        await self.save_devices([item])
        await asyncio.wait_for(self.module.entered.wait(), WAIT_SECONDS)
        self.assertEqual(len(self.module.calls), 1)

        self.hub.wake_radio(radio_id)
        self.hub.wake_radio(radio_id)
        self.hub.wake_radio(radio_id)
        self.assertEqual(self.hub.waiting_radio_ids, [radio_id])
        self.module.gate.set()
        await self.wait_for_sync()

        self.assertEqual(len(self.module.calls), 2)

    async def test_a_module_that_is_not_running_is_not_asked_and_one_switched_off_loses_its_speakers(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)
        self.assertEqual(len(self.module.calls), 1)

        async with session_factory() as session:
            answer = await ModuleController().switch_module(MODULE_NAME, False, session)
        await self.wait_for_sync()
        self.assertEqual(answer["state"], "off")
        self.assertFalse(self.hub.is_device_connected(MODULE_NAME, "k1"))
        self.assertEqual(len(self.module.calls), 1)
        self.assertEqual(self.hub.synced_module_names, {})
        rows = await self.list_devices()
        self.assertFalse(rows[0]["is_connected"])
        device = await self.find_device("k1")
        self.assertEqual(device.radio_id, radio_id)

        self.hub.wake_radio(radio_id)
        await self.wait_for_sync()
        self.assertEqual(len(self.module.calls), 1)

    async def test_a_deleted_radio_stops_its_speakers_and_they_stay_in_no_radio(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)

        response = await self.client.request("DELETE", "/radios/delete", json={"ids": [radio_id]})
        self.assertEqual(response.status_code, 204, msg=response.text)
        await self.wait_for_sync()

        self.assertEqual(self.module.list_keys(), [(radio_id, ["k1"]), (radio_id, [])])
        self.assertIsNone(self.module.calls[1]["playback"])
        device = await self.find_device("k1")
        self.assertIsNone(device.radio_id)

    async def test_the_hub_without_a_reader_says_so_when_it_has_speakers_to_sync(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        self.hub.find_states = None
        with self.assertLogs(HUB_LOGGER, level=logging.ERROR) as logs:
            await self.put_in_radio(device_id, radio_id)
        self.assertIn("did not give it the reader", logs.output[0])

    # endregion

    # region The volume the speaker says

    async def test_a_volume_reported_is_saved_and_never_sent_back(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)
        self.drain_devices()

        await self.hub.report_volume(MODULE_NAME, "k1", 35)
        await self.wait_for_sync()
        self.assertEqual((await self.find_device("k1")).volume, 35)
        self.assertEqual(len(self.module.calls), 1)
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id])])

        # The same volume again changes nothing
        await self.hub.report_volume(MODULE_NAME, "k1", 35)
        self.assertEqual(self.drain_devices(), [])

    async def test_the_hub_answers_the_modules_what_a_radio_sounds_and_its_clock(self) -> None:
        radio_id = await self.make_radio("Mix")
        response = await self.play_song(radio_id)
        self.assertEqual(response.status_code, 200, msg=response.text)

        state = await self.hub.read_radio_state(radio_id)
        self.assertEqual(state["song_id"], self.song_id)
        self.assertEqual(state["started_at"], response.json()["started_at"])
        self.assertEqual(self.hub.read_clock_offset(), self.player.clock_offset)

        self.hub.clock_offset = None
        with self.assertRaisesRegex(RuntimeError, "does not know the clock"):
            self.hub.read_clock_offset()

    # endregion

    # region The state the speaker says

    async def test_a_state_reported_is_kept_and_told_to_the_front_and_the_same_one_again_is_not(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        await self.put_in_radio(device_id, radio_id)
        self.drain_devices()
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k1"))

        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.CONNECTING)
        self.assertEqual(self.hub.read_device_state(MODULE_NAME, "k1"), DeviceState.CONNECTING)
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id])])

        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.CONNECTING)
        self.assertEqual(self.drain_devices(), [])

        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.READY)
        self.assertEqual(self.hub.read_device_state(MODULE_NAME, "k1"), DeviceState.READY)
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id])])

        # None forgets it, and saying it again changes nothing
        await self.hub.report_device_state(MODULE_NAME, "k1", None)
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k1"))
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id])])
        await self.hub.report_device_state(MODULE_NAME, "k1", None)
        self.assertEqual(self.drain_devices(), [])

        # A state never wakes a radio
        await self.wait_for_sync()
        self.assertEqual(len(self.module.calls), 1)

    async def test_the_state_is_in_the_list_and_in_the_answer_of_a_save_and_is_none_when_nobody_says_it(self) -> None:
        device_id = await self.report("k1")
        rows = await self.list_devices()
        self.assertIsNone(rows[0]["state"])
        self.assertTrue(rows[0]["is_connected"])

        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.PLAYING)
        rows = await self.list_devices()
        self.assertEqual(rows[0]["state"], "playing")
        self.assertTrue(rows[0]["is_connected"])
        response = await self.save_devices([build_save_item(device_id, volume=10)])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()[0]["state"], "playing")

        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.MUTED)
        rows = await self.list_devices()
        self.assertEqual(rows[0]["state"], "muted")

    async def test_a_state_reported_before_the_speaker_is_found_is_kept(self) -> None:
        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.CONNECTING)
        self.assertFalse(self.hub.is_device_connected(MODULE_NAME, "k1"))
        await self.hub.report_device(MODULE_NAME, "k1", "Kitchen")
        response = await self.save_devices([self.build_new_item("k1")])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()[0]["state"], "connecting")
        self.assertTrue(response.json()[0]["is_connected"])

    async def test_a_speaker_that_is_lost_forgets_its_state_and_the_one_of_the_same_key_of_another_module_stays(
            self) -> None:
        other = FakeOutputModule()
        self.add_module(OTHER_MODULE_NAME, other)
        await self.report("k1")
        await self.report("k1", module_name=OTHER_MODULE_NAME)
        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.READY)
        await self.hub.report_device_state(OTHER_MODULE_NAME, "k1", DeviceState.BUSY)

        await self.hub.report_device_lost(MODULE_NAME, "k1")
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k1"))
        self.assertEqual(self.hub.read_device_state(OTHER_MODULE_NAME, "k1"), DeviceState.BUSY)
        rows = await self.list_devices({"module": MODULE_NAME})
        self.assertIsNone(rows[0]["state"])
        self.assertFalse(rows[0]["is_connected"])

        # Found again it has none until the module says it
        await self.hub.report_device(MODULE_NAME, "k1", "Speaker k1")
        rows = await self.list_devices({"module": MODULE_NAME})
        self.assertIsNone(rows[0]["state"])
        self.assertTrue(rows[0]["is_connected"])

    async def test_a_module_switched_off_loses_the_states_of_its_speakers_also_the_ones_not_found(self) -> None:
        await self.report("k1")
        await self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.PLAYING)
        await self.hub.report_device_state(MODULE_NAME, "k2", DeviceState.CONNECTING)
        await self.hub.report_device_state(OTHER_MODULE_NAME, "k1", DeviceState.READY)
        self.drain_devices()

        async with session_factory() as session:
            await ModuleController().switch_module(MODULE_NAME, False, session)
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k1"))
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k2"))
        self.assertEqual(self.hub.read_device_state(OTHER_MODULE_NAME, "k1"), DeviceState.READY)
        self.assertEqual(self.drain_devices(), [build_devices_message([])])
        rows = await self.list_devices()
        self.assertIsNone(rows[0]["state"])

    async def test_two_quick_reports_stay_in_the_order_they_were_made(self) -> None:
        device_id = await self.report("k1")
        self.drain_devices()

        await asyncio.gather(
            self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.READY),
            self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.PLAYING),
        )
        self.assertEqual(self.hub.read_device_state(MODULE_NAME, "k1"), DeviceState.PLAYING)
        self.assertEqual(self.drain_devices(), [build_devices_message([device_id]), build_devices_message([device_id])])

        await asyncio.gather(
            self.hub.report_device_state(MODULE_NAME, "k1", DeviceState.READY),
            self.hub.report_device_state(MODULE_NAME, "k1", None),
        )
        self.assertIsNone(self.hub.read_device_state(MODULE_NAME, "k1"))
        rows = await self.list_devices()
        self.assertIsNone(rows[0]["state"])

    # endregion

    # region The routes

    async def test_the_list_filters_by_module_and_is_cut_by_the_server(self) -> None:
        other = FakeOutputModule()
        self.add_module(OTHER_MODULE_NAME, other)
        await self.report("k1", "Bedroom")
        await self.report("k2", "Attic")
        await self.report("k3", "Garage", module_name=OTHER_MODULE_NAME)

        rows = await self.list_devices({"module": MODULE_NAME})
        self.assertEqual([row["name"] for row in rows], ["Attic", "Bedroom"])
        self.assertEqual(len(await self.list_devices()), 3)

        body = {
            "filter": {
                "filters": {"module": MODULE_NAME},
            },
            "page": {
                "limit": 1,
            },
        }
        response = await self.client.request("QUERY", "/devices/list", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(len(response.json()["items"]), 1)
        self.assertEqual(response.json()["total"], 2)
        self.assertIsNotNone(response.json()["next_cursor"])

        body["filter"]["filters"] = {"name": "x"}
        response = await self.client.request("QUERY", "/devices/list", json=body)
        self.assertEqual(response.status_code, 422, msg=response.text)

    async def test_the_save_refuses_what_is_not_allowed_and_saves_nothing_of_the_batch(self) -> None:
        radio_id = await self.make_radio("Mix")
        first_id = await self.report("k1")
        second_id = await self.report("k2")
        await self.hub.report_device(MODULE_NAME, "k3", "Garage")
        refused = [
            (build_save_item(second_id, volume=101), 422, "volume"),
            (build_save_item(second_id, volume=-1), 422, "volume"),
            (build_save_item(second_id, volume="50"), 422, "volume"),
            (build_save_item(second_id, options={"output_delay_ms": 5001}), 422, "'output_delay_ms'"),
            (build_save_item(second_id, options={"output_delay_ms": -1}), 422, "'output_delay_ms'"),
            (build_save_item(second_id, output_delay_ms=30), 422, "'output_delay_ms' cannot be saved"),
            (build_save_item(second_id, radio_id="1"), 422, "id of a radio"),
            (build_save_item(second_id, name="Renamed"), 422, "'name' cannot be saved"),
            (build_save_item(second_id, module="other"), 422, "'module' cannot be saved"),
            (build_save_item(9999, volume=5), 404, "Device 9999 does not exist"),
            (build_save_item(second_id, radio_id=9999), 404, "Radios [9999] do not exist"),
            ({"volume": 5}, 422, "needs its module and its device_key"),
            (self.build_new_item("k3", name="Renamed"), 422, "'name' cannot be saved"),
            (self.build_new_item("k3", volume=101), 422, "volume"),
            (self.build_new_item("nobody"), 404, "does not find the device nobody"),
        ]
        for item, status_code, text in refused:
            response = await self.save_devices([build_save_item(first_id, radio_id=radio_id), item])
            self.assertEqual(response.status_code, status_code, msg=f"{item}: {response.text}")
            self.assertIn(text, response.text)
        self.assertIsNone((await self.find_device("k1")).radio_id)
        self.assertEqual(await self.count_devices(), 2)
        self.assertEqual(self.module.calls, [])

    async def test_a_save_takes_only_what_a_user_decides_and_answers_the_rows_with_their_connection(self) -> None:
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1")
        item = {
            "id": device_id,
            "radio_id": radio_id,
            "volume": 20,
            "label": "Kitchen sound",
            "options": {"output_delay_ms": 30},
        }
        response = await self.save_devices([item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        row = response.json()[0]
        self.assertEqual(row["id"], device_id)
        self.assertEqual(row["name"], "Speaker k1")
        self.assertEqual(row["device_key"], "k1")
        self.assertEqual(row["module"], MODULE_NAME)
        self.assertEqual(row["radio_id"], radio_id)
        self.assertEqual(row["volume"], 20)
        self.assertEqual(row["label"], "Kitchen sound")
        self.assertEqual(row["options"], {"output_delay_ms": 30})
        self.assertNotIn("output_delay_ms", row)
        self.assertTrue(row["is_connected"])
        await self.wait_for_sync()

    async def test_the_routes_need_the_permission_to_manage_the_settings(self) -> None:
        device_id = await self.report("k1")
        requests = [
            ("QUERY", "/devices/list", {}, 200),
            ("QUERY", "/devices/found", {"module": MODULE_NAME}, 200),
            ("POST", "/devices/save", [build_save_item(device_id, volume=5)], 200),
            ("DELETE", "/devices/delete", {"ids": [device_id]}, 204),
        ]
        await self.client.post("/auth/logout")
        for method, path, body, _ in requests:
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, 401, msg=f"{path}: {response.text}")

        await self.log_in("listener")
        for method, path, body, _ in requests:
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, 403, msg=f"{path}: {response.text}")
        self.assertIsNone((await self.find_device("k1")).volume)

        await self.log_in("admin")
        for method, path, body, status_code in requests:
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, status_code, msg=f"{path}: {response.text}")

    # endregion

    # region The label

    async def test_a_label_is_stripped_a_blank_one_is_none_and_the_name_the_speaker_reports_never_touches_it(self) -> None:
        device_id = await self.report("k1", "Kitchen")
        response = await self.save_devices([build_save_item(device_id, label="  Big speaker  ")])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()[0]["label"], "Big speaker")

        # A save that says nothing of the label leaves it, and so does the name the speaker reports
        response = await self.save_devices([build_save_item(device_id, volume=5)])
        self.assertEqual(response.status_code, 200, msg=response.text)
        await self.hub.report_device(MODULE_NAME, "k1", "Pantry")
        device = await self.find_device("k1")
        self.assertEqual(device.name, "Pantry")
        self.assertEqual(device.label, "Big speaker")

        for blank in ("", "   ", None):
            response = await self.save_devices([build_save_item(device_id, label="Again")])
            self.assertEqual(response.status_code, 200, msg=response.text)
            response = await self.save_devices([build_save_item(device_id, label=blank)])
            self.assertEqual(response.status_code, 200, msg=response.text)
            self.assertIsNone(response.json()[0]["label"])
            self.assertIsNone((await self.find_device("k1")).label)

        # A new speaker can bring its label
        await self.hub.report_device(MODULE_NAME, "k2", "Office")
        response = await self.save_devices([self.build_new_item("k2", label=" Attic ")])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual((await self.find_device("k2")).label, "Attic")

    async def test_a_label_is_a_text_of_255_characters_at_most_once_stripped(self) -> None:
        device_id = await self.report("k1")
        longest = "x" * 255
        response = await self.save_devices([build_save_item(device_id, label=" " + longest + " ")])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual((await self.find_device("k1")).label, longest)

        refused = [
            (5, "label of a device is a text"),
            (["a"], "label of a device is a text"),
            ("x" * 256, "255 characters at most"),
        ]
        for label, text in refused:
            response = await self.save_devices([build_save_item(device_id, label=label)])
            self.assertEqual(response.status_code, 422, msg=f"{label}: {response.text}")
            self.assertIn(text, response.text)
        self.assertEqual((await self.find_device("k1")).label, longest)

    async def test_the_list_is_ordered_by_the_name_that_is_shown_also_across_two_pages(self) -> None:
        await self.report("k1", "Bedroom")
        second_id = await self.report("k2", "Attic")
        third_id = await self.report("k3", "Garage")
        await self.report("k4", "Kitchen")
        items = [
            build_save_item(second_id, label="Zulu"),
            build_save_item(third_id, label="Basement"),
        ]
        response = await self.save_devices(items)
        self.assertEqual(response.status_code, 200, msg=response.text)

        # The label counts and the name behind it does not: Basement, Bedroom, Kitchen, Zulu
        rows = await self.list_devices()
        self.assertEqual([row["device_key"] for row in rows], ["k3", "k1", "k4", "k2"])

        body = {
            "filter": {},
            "page": {"limit": 2},
        }
        response = await self.client.request("QUERY", "/devices/list", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual([row["device_key"] for row in response.json()["items"]], ["k3", "k1"])
        self.assertIsNotNone(response.json()["next_cursor"])

        body["page"]["cursor"] = response.json()["next_cursor"]
        response = await self.client.request("QUERY", "/devices/list", json=body)
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual([row["device_key"] for row in response.json()["items"]], ["k4", "k2"])
        self.assertIsNone(response.json()["next_cursor"])

    # endregion

    # region The options

    async def test_the_options_are_refused_for_each_reason_and_nothing_of_the_batch_is_saved(self) -> None:
        self.add_options_module()
        first_id = await self.report("k1", module_name=OPTIONS_MODULE_NAME)
        second_id = await self.report("k2", module_name=OPTIONS_MODULE_NAME)
        await self.hub.report_device(OPTIONS_MODULE_NAME, "k3", "Garage")
        refused = [
            ("fast", "options of a device are an object"),
            (None, "options of a device are an object"),
            ({"speed": 1}, "option 'speed' is not declared by the module optionspeakers"),
            ({"output_delay_ms": "5"}, "option 'output_delay_ms' of a device is a whole number"),
            ({"output_delay_ms": True}, "option 'output_delay_ms' of a device is a whole number"),
            ({"output_delay_ms": 1.5}, "option 'output_delay_ms' of a device is a whole number"),
            ({"output_delay_ms": -1}, "option 'output_delay_ms' of a device is 0 at least"),
            ({"output_delay_ms": 5001}, "option 'output_delay_ms' of a device is 5000 at most"),
            ({"mode": "surround"}, "option 'mode' of a device is one of ['stereo', 'mono']"),
            ({"mode": 3}, "option 'mode' of a device is a text"),
            ({"boost": 1}, "option 'boost' of a device is true or false"),
            ({"gain": True}, "option 'gain' of a device is a number"),
            ({"gain": "1"}, "option 'gain' of a device is a number"),
            ({"gain": -0.5}, "option 'gain' of a device is 0.0 at least"),
            ({"gain": 2.5}, "option 'gain' of a device is 2.0 at most"),
            ({"channel": None}, "option 'channel' of a device is required"),
            ({"channel": 9}, "option 'channel' of a device is 8 at most"),
        ]
        for options, text in refused:
            batch = [
                build_save_item(second_id, volume=30),
                build_save_item(first_id, options=options),
            ]
            response = await self.save_devices(batch)
            self.assertEqual(response.status_code, 422, msg=f"{options}: {response.text}")
            self.assertIn(text, response.text)
        new_item = self.build_new_item("k3", module_name=OPTIONS_MODULE_NAME, options={"speed": 1})
        response = await self.save_devices([build_save_item(second_id, volume=30), new_item])
        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertIn("option 'speed' is not declared", response.text)

        self.assertIsNone((await self.find_device("k2", OPTIONS_MODULE_NAME)).volume)
        self.assertEqual((await self.find_device("k1", OPTIONS_MODULE_NAME)).options, {})
        self.assertEqual(await self.count_devices(), 2)

    async def test_the_options_that_are_valid_are_saved_whole_and_a_new_speaker_has_none_at_first(self) -> None:
        self.add_options_module()
        device_id = await self.report("k1", module_name=OPTIONS_MODULE_NAME)
        self.assertEqual((await self.find_device("k1", OPTIONS_MODULE_NAME)).options, {})

        options = {
            "mode": "mono",
            "boost": True,
            "gain": 2,
            "output_delay_ms": None,
        }
        response = await self.save_devices([build_save_item(device_id, options=options)])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json()[0]["options"], options)

        # What is saved replaces the object that was there
        response = await self.save_devices([build_save_item(device_id, options={"channel": 8})])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual((await self.find_device("k1", OPTIONS_MODULE_NAME)).options, {"channel": 8})
        response = await self.save_devices([build_save_item(device_id, options={})])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual((await self.find_device("k1", OPTIONS_MODULE_NAME)).options, {})

        # A new speaker can bring its options
        await self.hub.report_device(OPTIONS_MODULE_NAME, "k2", "Office")
        new_item = self.build_new_item("k2", module_name=OPTIONS_MODULE_NAME, options={"mode": "mono"})
        response = await self.save_devices([new_item])
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual((await self.find_device("k2", OPTIONS_MODULE_NAME)).options, {"mode": "mono"})

    async def test_a_speaker_gets_every_declared_option_with_the_saved_value_or_the_default(self) -> None:
        module = self.add_options_module()
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1", module_name=OPTIONS_MODULE_NAME)
        await self.put_in_radio(device_id, radio_id)
        self.assertEqual(module.calls[0]["devices"][0]["options"], build_default_options())

        options = {
            "mode": "mono",
            "gain": 0.5,
        }
        await self.put_in_radio(device_id, radio_id, options=options)
        self.assertEqual(module.calls[1]["devices"][0]["options"], build_default_options(mode="mono", gain=0.5))

        # Saved whole: what is not in the new object is the default again, and a null is not set
        options = {
            "boost": True,
            "mode": None,
        }
        await self.put_in_radio(device_id, radio_id, options=options)
        self.assertEqual(module.calls[2]["devices"][0]["options"], build_default_options(boost=True))

    async def test_a_saved_option_that_is_not_declared_any_more_is_not_sent(self) -> None:
        module = self.add_options_module()
        radio_id = await self.make_radio("Mix")
        device_id = await self.report("k1", module_name=OPTIONS_MODULE_NAME)
        options = {
            "mode": "mono",
            "gain": 1.5,
        }
        await self.put_in_radio(device_id, radio_id, options=options)
        self.assertEqual(module.calls[0]["devices"][0]["options"], build_default_options(mode="mono", gain=1.5))

        module.fields = module.fields[:3] + module.fields[4:]
        self.hub.wake_radio(radio_id)
        await self.wait_for_sync()
        expected = build_default_options(mode="mono")
        del expected["gain"]
        self.assertEqual(module.calls[1]["devices"][0]["options"], expected)
        self.assertEqual((await self.find_device("k1", OPTIONS_MODULE_NAME)).options, options)

    async def test_the_options_are_refused_when_the_module_of_the_speaker_is_not_loaded(self) -> None:
        gone_id = await self.report("k1", module_name=GONE_MODULE_NAME)
        broken_id = await self.report("k2", module_name=BROKEN_MODULE_NAME)
        broken = LoadedModule(BROKEN_MODULE_NAME, "", 100, "error", "It failed to load", None)
        get_module_registry().modules_by_name[BROKEN_MODULE_NAME] = broken
        cases = [
            (gone_id, "k1", GONE_MODULE_NAME),
            (broken_id, "k2", BROKEN_MODULE_NAME),
        ]
        for device_id, device_key, module_name in cases:
            response = await self.save_devices([build_save_item(device_id, options={})])
            self.assertEqual(response.status_code, 422, msg=response.text)
            text = f"The module {module_name} is not loaded, so the options of its devices cannot be saved"
            self.assertIn(text, response.text)

            # What is not options is saved
            response = await self.save_devices([build_save_item(device_id, label="Still here", volume=10)])
            self.assertEqual(response.status_code, 200, msg=response.text)
            device = await self.find_device(device_key, module_name)
            self.assertEqual(device.label, "Still here")

    async def test_a_field_with_a_type_that_is_none_of_the_four_raises(self) -> None:
        self.add_module(BAD_MODULE_NAME, FakeBadFieldsModule())
        device_id = await self.report("k1", module_name=BAD_MODULE_NAME)
        async with session_factory() as session:
            with self.assertRaises(ValueError) as raised:
                await DeviceService(session).save([build_save_item(device_id, options={})])
        message = "The device field color of the module badspeakers has the type list, which is not one of "
        self.assertEqual(str(raised.exception), message + "int, float, bool, string")

    # endregion

    # region The capability

    async def test_only_a_module_that_overrides_sync_radio_has_the_output_capability(self) -> None:
        self.assertFalse(Module().has_capability(ModuleCapability.OUTPUT))
        self.assertTrue(self.module.has_capability(ModuleCapability.OUTPUT))

        response = await self.client.request("QUERY", "/modules/list", json={})
        self.assertEqual(response.status_code, 200, msg=response.text)
        modules = {}
        for module in response.json():
            modules[module["name"]] = module
        self.assertIn("output", modules[MODULE_NAME]["capabilities"])

    async def test_the_module_list_gives_the_fields_of_the_speakers_of_each_module(self) -> None:
        options_module = self.add_options_module()
        broken = LoadedModule(BROKEN_MODULE_NAME, "", 100, "error", "It failed to load", None)
        get_module_registry().modules_by_name[BROKEN_MODULE_NAME] = broken
        self.assertEqual(Module().list_device_fields(), [])

        response = await self.client.request("QUERY", "/modules/list", json={})
        self.assertEqual(response.status_code, 200, msg=response.text)
        modules = {}
        for module in response.json():
            modules[module["name"]] = module
        delay_field = build_field("output_delay_ms", "int", None, minimum=0, maximum=5000)
        self.assertEqual(modules[MODULE_NAME]["device_fields"], [delay_field])
        self.assertEqual(modules[OPTIONS_MODULE_NAME]["device_fields"], options_module.fields)
        self.assertEqual(modules[BROKEN_MODULE_NAME]["device_fields"], [])

    # endregion


if __name__ == "__main__":
    unittest.main()
