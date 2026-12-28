import unittest

from ov_radio.testing.database_test_case import DatabaseTestCase

from sqlalchemy import select

import ov_radio.models  # noqa: F401
from ov_radio.controllers.http.access.api_key_controller import ApiKeyController
from ov_radio.database.sessions import session_factory
from ov_radio.models.api_key import ApiKey
from ov_radio.models.setting import Setting
from ov_radio.models.user import User
from ov_radio.services.crud.api_key_service import ApiKeyService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.secret_cipher import SecretCipher, get_secret_cipher


class TestSecretCipher(unittest.TestCase):

    def test_round_trip_with_a_new_nonce_each_time(self) -> None:
        cipher = SecretCipher("one")
        first = cipher.encrypt("hello")
        second = cipher.encrypt("hello")
        self.assertNotEqual(first, second)
        self.assertTrue(cipher.is_encrypted(first))
        self.assertEqual(cipher.decrypt(first), "hello")
        self.assertEqual(cipher.decrypt(second), "hello")

    def test_another_secret_key_or_a_changed_text_does_not_open(self) -> None:
        token = SecretCipher("one").encrypt("hello")
        with self.assertRaises(ValueError):
            SecretCipher("two").decrypt(token)
        raw = bytearray(token.encode())
        raw[-2] = ord("A") if raw[-2] != ord("A") else ord("B")
        with self.assertRaises(ValueError):
            SecretCipher("one").decrypt(raw.decode())

    def test_lookup_hash_is_fixed_and_keyed(self) -> None:
        one = SecretCipher("one")
        self.assertEqual(one.make_lookup_hash("abc"), one.make_lookup_hash("abc"))
        self.assertNotEqual(one.make_lookup_hash("abc"), SecretCipher("two").make_lookup_hash("abc"))
        self.assertEqual(len(one.make_lookup_hash("abc")), 64)


class TestStoredSecrets(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        async with session_factory() as session:
            session.add(User(name="u", password="x", permissions=[]))
            await session.commit()

    async def find_setting(self, key: str) -> Setting:
        async with session_factory() as session:
            return await session.scalar(select(Setting).where(Setting.key == key))

    async def test_secret_setting_is_stored_encrypted(self) -> None:
        async with session_factory() as session:
            service = SettingService(session)
            await service.register("mod.token", "secret", None, {})
            await service.register("mod.plain", "string", "x", {})
            stored = await self.find_setting("mod.token")
            await service.save([{"id": stored.id, "value": "s3cret"}, {"key": "mod.other", "type": "secret", "value": "two"}])
        token = await self.find_setting("mod.token")
        self.assertTrue(get_secret_cipher().is_encrypted(token.value))
        self.assertNotIn("s3cret", token.value)
        self.assertTrue(get_secret_cipher().is_encrypted((await self.find_setting("mod.other")).value))
        async with session_factory() as session:
            service = SettingService(session)
            self.assertEqual(await service.get_value("mod.token"), "s3cret")
            self.assertEqual(await service.get_values_by_prefix("mod."), {"token": "s3cret", "plain": "x", "other": "two"})

    async def test_empty_secret_stays_empty(self) -> None:
        async with session_factory() as session:
            service = SettingService(session)
            await service.register("mod.token", "secret", None, {})
            stored = await self.find_setting("mod.token")
            await service.save([{"id": stored.id, "value": ""}])
            self.assertEqual(await service.get_value("mod.token"), "")

    async def test_secret_saved_in_clear_is_encrypted_on_register(self) -> None:
        async with session_factory() as session:
            session.add(Setting(key="mod.token", type="secret", options={}, value="old clear"))
            await session.commit()
        async with session_factory() as session:
            await SettingService(session).register("mod.token", "secret", None, {})
        self.assertTrue(get_secret_cipher().is_encrypted((await self.find_setting("mod.token")).value))
        async with session_factory() as session:
            self.assertEqual(await SettingService(session).get_value("mod.token"), "old clear")

    async def test_secret_of_another_secret_key_says_so(self) -> None:
        async with session_factory() as session:
            session.add(Setting(key="mod.token", type="secret", options={}, value=SecretCipher("other").encrypt("x")))
            await session.commit()
        async with session_factory() as session:
            with self.assertRaisesRegex(ValueError, "Setting mod.token: .*set it again"):
                await SettingService(session).get_value("mod.token")

    async def test_api_key_is_made_by_the_server(self) -> None:
        async with session_factory() as session:
            api_key, key = await ApiKeyService(session).create_key(1, "Symfonium", [])
        self.assertEqual(len(key), 64)
        async with session_factory() as session:
            row = await session.get(ApiKey, api_key.id)
        self.assertNotIn(key, row.key_hash)
        self.assertNotIn(key, row.key_encrypted)
        self.assertEqual(get_secret_cipher().decrypt(row.key_encrypted), key)
        async with session_factory() as session:
            service = ApiKeyService(session)
            self.assertEqual((await service.find_by_key(key)).id, api_key.id)
            self.assertIsNone(await service.find_by_key(key[:-1] + "0" if key[-1] != "0" else key[:-1] + "1"))

    async def test_saving_a_key_changes_only_its_name(self) -> None:
        async with session_factory() as session:
            api_key, key = await ApiKeyService(session).create_key(1, "a", [])
        async with session_factory() as session:
            await ApiKeyService(session).save([{"id": api_key.id, "name": "b", "key_hash": "0" * 64, "key_encrypted": "x"}])
        async with session_factory() as session:
            found = await ApiKeyService(session).find_by_key(key)
        self.assertEqual(found.name, "b")

    async def test_controller_makes_keys_only_through_create(self) -> None:
        controller = ApiKeyController()
        item = {
            "user_id": 1,
            "name": "x",
            "key_hash": "0" * 64,
        }
        async with session_factory() as session:
            user = await session.get(User, 1)
            with self.assertRaisesRegex(ValueError, "POST /api-keys/create"):
                await controller.save_models([item], session, user)
        async with session_factory() as session:
            user = await session.get(User, 1)
            answer = await controller.create_key(1, "x", [], session, user)
        self.assertEqual(set(answer), {"api_key", "key"})
        self.assertNotIn("key_hash", answer["api_key"])
        self.assertNotIn("key_encrypted", answer["api_key"])


if __name__ == "__main__":
    unittest.main()
