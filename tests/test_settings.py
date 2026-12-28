import ov_radio.testing.test_environment  # noqa: F401

import unittest

from ov_radio.database.sessions import session_factory
from ov_radio.models.user import Permission
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.testing.http_test_case import HttpTestCase


class TestSettings(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("admin", [Permission.SETTINGS_MANAGE])

    async def register(self, key: str, setting_type: str, default: object, options: dict) -> None:
        async with session_factory() as session:
            await SettingService(session).register(key, setting_type, default, options)

    async def get_value(self, key: str) -> object:
        async with session_factory() as session:
            return await SettingService(session).get_value(key)

    async def test_a_new_key_takes_its_default_and_a_known_one_keeps_its_value(self) -> None:
        await self.register("mod.size", "int", 5, {"minimum": 1})
        self.assertEqual(await self.get_value("mod.size"), 5)
        await self.save_setting("mod.size", 9)

        # The code changes the default and the options: the value stays, the options follow the code
        await self.register("mod.size", "int", 7, {"minimum": 2, "maximum": 10})
        self.assertEqual(await self.get_value("mod.size"), 9)
        response = await self.client.request("QUERY", "/settings/list")
        rows = {}
        for row in response.json():
            rows[row["key"]] = row
        self.assertEqual(rows["mod.size"]["options"], {"minimum": 2, "maximum": 10})

    async def test_an_unregistered_key_is_not_found(self) -> None:
        with self.assertRaisesRegex(LookupError, "Setting nope.key is not registered"):
            await self.get_value("nope.key")
        with self.assertRaisesRegex(LookupError, "Setting nope.key is not registered"):
            async with session_factory() as session:
                await SettingService(session).find_id_by_key("nope.key")

    async def test_the_values_of_a_prefix_come_without_it(self) -> None:
        await self.register("mod.one", "string", "a", {})
        await self.register("mod.two", "bool", True, {})
        await self.register("other.one", "string", "b", {})
        async with session_factory() as session:
            values = await SettingService(session).get_values_by_prefix("mod.")
        self.assertEqual(values, {"one": "a", "two": True})

    async def test_the_list_never_sends_a_secret_and_says_whether_it_is_set(self) -> None:
        await self.register("mod.token", "secret", None, {})
        await self.register("mod.other_token", "secret", None, {})
        await self.register("mod.name", "string", "", {})
        await self.save_setting("mod.token", "s3cret")

        response = await self.client.request("QUERY", "/settings/list")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("s3cret", response.text)
        self.assertNotIn("enc:v1:", response.text)
        rows = {}
        for row in response.json():
            rows[row["key"]] = row
        self.assertEqual((rows["mod.token"]["value"], rows["mod.token"]["is_set"]), (None, True))
        self.assertEqual((rows["mod.other_token"]["value"], rows["mod.other_token"]["is_set"]), (None, False))
        self.assertEqual((rows["mod.name"]["value"], rows["mod.name"]["is_set"]), ("", False))

    async def test_only_a_user_that_manages_the_settings_sees_them(self) -> None:
        # Managing the users does not open them
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE])
        self.assertEqual((await self.client.request("QUERY", "/settings/list")).status_code, 403)


if __name__ == "__main__":
    unittest.main()
