import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import unittest
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal
from unittest import mock

from sqlalchemy import select

from ov_radio.controllers.http.ingest.download_controller import DownloadController
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import engine, session_factory
from ov_radio.models.account import Account, AccountStatus
from ov_radio.models.song import Song, SongOrigin
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules import module_blocks
from ov_radio.modules.accounts.account_folders import get_account_dir, get_accounts_dir
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.errors.account_rejected_error import AccountRejectedError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.suggest_flow import SuggestFlow
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.account_service import AccountService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.works.worker_status_service import WorkerStatusService
from ov_radio.testing.catalog_samples import iterate_no_songs, make_source_form
from ov_radio.testing.http_test_case import HttpTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.system.account_worker import AccountWorker

MODULE_NAME = "fakeaccounts"
ACCOUNT_NAME = "fakeaccount"
SOURCE_TYPE = "fakeaccounts.test"
SERVER_ONLY_NAME = "fakeserveronly"

# What the fake account does when it is renewed
RENEW_OK = "ok"
RENEW_EXPIRED = "expired"
RENEW_TEMPORARY = "temporary"

# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5

REFUSED = "refused"


def make_source(ref: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "type": SOURCE_TYPE,
        "ref": ref,
        "options": {},
        "sync_deletes": False,
        "sync_interval_hours": None,
    }


class FakeAccount(ExternalAccount):
    # An account the test controls: its renew does what renew_mode says, and may wait for the test
    NAME = ACCOUNT_NAME
    SCOPES = (AccountScope.SERVER, AccountScope.USER)

    renew_mode = RENEW_OK
    renew_ids: list[int] = []
    renew_hold: asyncio.Event | None = None
    renew_entered: asyncio.Event = asyncio.Event()
    # Connections of the pool in use when the service was asked to connect
    connect_held_count: int | None = None

    @classmethod
    def list_fields(cls) -> list[dict[str, Any]]:
        secret_field = {
            "key": "secret",
            "type": "secret",
            "default": None,
            "required": True,
        }
        return [secret_field]

    async def connect(self, values: dict[str, Any]) -> None:
        FakeAccount.connect_held_count = engine.pool.checkedout()
        if values["secret"] == "bad":
            raise AccountRejectedError("The fake service refuses those values")
        self.values = {
            "secret": values["secret"],
        }

    async def renew(self) -> None:
        FakeAccount.renew_ids.append(self.account_id)
        FakeAccount.renew_entered.set()
        if FakeAccount.renew_hold is not None:
            await FakeAccount.renew_hold.wait()
        if FakeAccount.renew_mode == RENEW_EXPIRED:
            raise AccountExpiredError("The session is dead")
        if FakeAccount.renew_mode == RENEW_TEMPORARY:
            raise RuntimeError("The service did not answer")
        self.values = {
            "secret": self.values["secret"] + "+",
        }

    def get_renew_at(self) -> Any:
        return utc_now() + timedelta(hours=1)


class FakeServerOnlyAccount(FakeAccount):
    NAME = SERVER_ONLY_NAME
    SCOPES = (AccountScope.SERVER,)


class FakeNoScopeAccount(FakeAccount):
    NAME = "fakenoscope"
    SCOPES = ()


class FakeOtherAccount(FakeAccount):
    NAME = "fakeother"


class FakeNoScopeModule(Module):
    ACCOUNTS = (FakeNoScopeAccount,)


class FakeWrongDownloadModule(Module):
    ACCOUNTS = (FakeOtherAccount,)
    DOWNLOAD_ACCOUNT = ACCOUNT_NAME


class FakeAccountModule(Module):
    # A module whose downloads use an account: a call whose account has the secret REFUSED is refused by its service
    ACCOUNTS = (FakeAccount, FakeServerOnlyAccount)
    DOWNLOAD_ACCOUNT = ACCOUNT_NAME

    def __init__(self) -> None:
        # The id of the account of each call to download_source (None without), and the calls of the other methods
        self.used_account_ids: list[int | None] = []
        self.personal_calls: list[ModuleContext] = []
        self.meta_calls: list[ModuleContext] = []

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(SOURCE_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        account = call.accounts[ACCOUNT_NAME]
        if account is None:
            self.used_account_ids.append(None)
            return iterate_no_songs()
        self.used_account_ids.append(account.account_id)
        if account.values["secret"] == REFUSED:
            raise ModuleBlockedError("The service refuses everything")
        return iterate_no_songs()

    async def process_songs(self, song_ids: list[int], call: ModuleContext) -> ProcessedSongs:
        self.meta_calls.append(call)
        return ProcessedSongs(failed={}, merged={})

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        self.personal_calls.append(context)
        return []


class TestExternalAccounts(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        FakeAccount.renew_mode = RENEW_OK
        FakeAccount.renew_ids = []
        FakeAccount.renew_hold = None
        FakeAccount.renew_entered = asyncio.Event()
        FakeAccount.connect_held_count = None
        self.module = FakeAccountModule()
        self.loaded = self.add_module(MODULE_NAME, self.module)
        await get_module_registry().start_module(self.loaded)
        await self.register_settings()
        self.enterContext(mock.patch.object(module_blocks.logger, "error"))
        self.first_id = await self.create_user("first", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        self.second_id = await self.create_user("second", [Permission.LIBRARY_VIEW, Permission.LIBRARY_ADD])
        admin_permissions = [Permission.LIBRARY_VIEW, Permission.USERS_MANAGE, Permission.SETTINGS_MANAGE]
        self.admin_id = await self.create_user("admin", admin_permissions)

    # region Helpers

    async def save_account(self, user_id: int | None, secret: str, renew_at: Any = None) -> int:
        async with session_factory() as session:
            values = {
                "secret": secret,
            }
            account = await AccountService(session).connect_account(user_id, ACCOUNT_NAME, values, renew_at)
        return account.id

    async def find_account(self, account_id: int) -> Account | None:
        async with session_factory() as session:
            found = await AccountService(session).find_by_ids([account_id])
        if not found:
            return None
        return found[0]

    async def read_values(self, account_id: int) -> dict[str, Any]:
        async with session_factory() as session:
            service = AccountService(session)
            found = await service.find_by_ids([account_id])
            return service.read_values(found[0])

    async def assert_secret(self, account_id: int, secret: str) -> None:
        values = await self.read_values(account_id)
        self.assertEqual(values["secret"], secret)

    async def connect(self, user_name: str, scope: str, secret: str) -> Any:
        await self.log_in(user_name)
        body = {
            "name": ACCOUNT_NAME,
            "scope": scope,
            "values": {
                "secret": secret,
            },
        }
        return await self.client.post("/accounts/connect", json=body)

    async def list_accounts(self, user_name: str, scope: str) -> Any:
        await self.log_in(user_name)
        body = {
            "scope": scope,
        }
        return await self.client.request("QUERY", "/accounts/list", json=body)

    async def delete_account(self, user_name: str, scope: str) -> Any:
        await self.log_in(user_name)
        body = {
            "name": ACCOUNT_NAME,
            "scope": scope,
        }
        return await self.client.request("DELETE", "/accounts/delete", json=body)

    async def build_context(self, purpose: CallPurpose, user_id: int | None) -> ModuleContext:
        async with session_factory() as session:
            return await ModuleContextBuilder(session).build_context(self.module, purpose, user_id, None)

    async def save_download_work(self, user_id: int | None) -> int:
        item = {
            "type": WorkType.DOWNLOAD,
            "payload": {
                "source": {
                    "type": SOURCE_TYPE,
                    "ref": {},
                    "options": {},
                },
                "origin": SongOrigin.SINGLE_DOWNLOAD,
                "hint": None,
                "account_user_id": user_id,
            },
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def run_download_work(self, user_id: int | None) -> int:
        work_id = await self.save_download_work(user_id)
        await get_download_worker().run_work(work_id)
        return work_id

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            found = await WorkService(session).find_by_ids([work_id])
        if not found:
            return None
        return found[0]

    def assert_no_secret(self, text: str) -> None:
        self.assertNotIn("secret-value", text)
        self.assertNotIn("values_encrypted", text)
        self.assertNotIn("enc:v1", text)

    # endregion

    # region The API

    async def test_a_user_connects_lists_and_disconnects_an_account(self) -> None:
        connected = await self.connect("first", "user", "secret-value")
        self.assertEqual(connected.status_code, 200)
        self.assertEqual(connected.json()["name"], ACCOUNT_NAME)
        self.assertEqual(connected.json()["status"], "connected")

        listed = await self.list_accounts("first", "user")
        self.assertEqual([row["name"] for row in listed.json()], [ACCOUNT_NAME])

        self.assertEqual((await self.delete_account("first", "user")).status_code, 204)
        self.assertEqual((await self.list_accounts("first", "user")).json(), [])

    async def test_the_types_say_the_module_scopes_and_fields(self) -> None:
        await self.log_in("first")
        answer = await self.client.request("QUERY", "/accounts/types")
        types = {}
        for item in answer.json():
            types[item["name"]] = item
        self.assertEqual(types[ACCOUNT_NAME]["module"], MODULE_NAME)
        self.assertEqual(types[ACCOUNT_NAME]["scopes"], ["server", "user"])
        self.assertEqual(types[ACCOUNT_NAME]["fields"][0]["key"], "secret")
        self.assertEqual(types[SERVER_ONLY_NAME]["scopes"], ["server"])

    async def test_a_scope_the_type_does_not_declare_is_a_422(self) -> None:
        await self.log_in("first")
        body = {
            "name": SERVER_ONLY_NAME,
            "scope": "user",
            "values": {
                "secret": "s",
            },
        }
        answer = await self.client.post("/accounts/connect", json=body)
        self.assertEqual(answer.status_code, 422)

    async def test_the_scope_server_needs_the_permission_to_manage_the_settings(self) -> None:
        self.assertEqual((await self.connect("first", "server", "s")).status_code, 403)
        self.assertEqual((await self.list_accounts("first", "server")).status_code, 403)
        self.assertEqual((await self.connect("admin", "server", "s")).status_code, 200)
        self.assertEqual(len((await self.list_accounts("admin", "server")).json()), 1)

    async def test_nobody_reaches_the_account_of_another_user_the_admin_included(self) -> None:
        await self.connect("first", "user", "s")

        self.assertEqual((await self.list_accounts("second", "user")).json(), [])
        self.assertEqual((await self.list_accounts("admin", "user")).json(), [])
        self.assertEqual((await self.list_accounts("admin", "server")).json(), [])
        self.assertEqual((await self.delete_account("second", "user")).status_code, 404)
        self.assertEqual((await self.delete_account("admin", "user")).status_code, 404)
        self.assertEqual(len((await self.list_accounts("first", "user")).json()), 1)

    async def test_no_connection_is_held_while_the_service_checks_the_values(self) -> None:
        connected = await self.connect("first", "user", "secret-value")

        self.assertEqual(connected.status_code, 200)
        self.assertEqual(FakeAccount.connect_held_count, 0)

    async def test_a_rejected_connect_keeps_the_old_account(self) -> None:
        connected = await self.connect("first", "user", "secret-value")
        account_id = connected.json()["id"]

        rejected = await self.connect("first", "user", "bad")

        self.assertEqual(rejected.status_code, 422)
        self.assertIn("refuses", rejected.json()["detail"])
        await self.assert_secret(account_id, "secret-value")

    async def test_connecting_again_replaces_the_account_of_the_user_and_the_server(self) -> None:
        first = await self.connect("first", "user", "one")
        second = await self.connect("first", "user", "two")
        server_first = await self.connect("admin", "server", "one")
        server_second = await self.connect("admin", "server", "two")

        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(server_first.json()["id"], server_second.json()["id"])
        await self.assert_secret(second.json()["id"], "two")
        await self.assert_secret(server_second.json()["id"], "two")

    async def test_the_secrets_are_in_no_answer_and_not_in_clear_in_the_database(self) -> None:
        connected = await self.connect("first", "user", "secret-value")
        listed = await self.list_accounts("first", "user")
        await self.log_in("first")
        types = await self.client.request("QUERY", "/accounts/types")

        for answer in (connected, listed, types):
            self.assert_no_secret(answer.text)
        account = await self.find_account(connected.json()["id"])
        self.assertNotIn("secret-value", account.values_encrypted)
        self.assertEqual(sorted(connected.json()), ["id", "last_error", "name", "renew_at", "status", "updated_at"])

    async def test_a_deleted_account_loses_its_folder_and_its_block(self) -> None:
        account_id = await self.save_account(self.first_id, REFUSED)
        await self.run_download_work(self.first_id)
        blocks = get_module_registry().blocks
        self.assertIsNotNone(blocks.find_block(MODULE_NAME, account_id))
        folder = get_account_dir(account_id)
        folder.mkdir(parents=True)

        await self.delete_account("first", "user")

        self.assertFalse(folder.exists())
        self.assertIsNone(blocks.find_block(MODULE_NAME, account_id))
        self.assertIsNone(await self.find_account(account_id))

    # endregion

    # region Loading

    async def test_a_module_whose_account_name_is_taken_by_an_earlier_module_fails_to_load(self) -> None:
        later = self.add_module("fakeaccountslater", FakeAccountModule(), 500)

        get_module_registry().check_accounts()

        self.assertEqual(later.state, "error")
        self.assertIn(f"Account {ACCOUNT_NAME} is already declared by module {MODULE_NAME}", later.error)
        self.assertIsNone(later.instance)
        self.assertIsNotNone(self.loaded.instance)

    async def test_a_module_with_an_account_without_scopes_fails_to_load(self) -> None:
        loaded = self.add_module("fakenoscopes", FakeNoScopeModule(), 500)

        get_module_registry().check_accounts()

        self.assertEqual(loaded.state, "error")
        self.assertIn("has no scopes", loaded.error)

    async def test_a_module_whose_download_account_is_not_one_of_its_accounts_fails_to_load(self) -> None:
        loaded = self.add_module("fakewrongdownload", FakeWrongDownloadModule(), 500)

        get_module_registry().check_accounts()

        self.assertEqual(loaded.state, "error")
        self.assertIn(f"DOWNLOAD_ACCOUNT {ACCOUNT_NAME}", loaded.error)

    # endregion

    # region The choice of account

    async def test_a_download_gets_the_account_of_the_user_else_the_one_of_the_server_else_none(self) -> None:
        self.assertIsNone((await self.build_context(CallPurpose.DOWNLOAD, self.first_id)).accounts[ACCOUNT_NAME])
        server_id = await self.save_account(None, "server")
        user_id = await self.save_account(self.first_id, "user")

        own = await self.build_context(CallPurpose.DOWNLOAD, self.first_id)
        other = await self.build_context(CallPurpose.DOWNLOAD, self.second_id)
        nobody = await self.build_context(CallPurpose.DOWNLOAD, None)

        self.assertEqual(own.accounts[ACCOUNT_NAME].account_id, user_id)
        self.assertEqual(own.accounts[ACCOUNT_NAME].values["secret"], "user")
        self.assertEqual(other.accounts[ACCOUNT_NAME].account_id, server_id)
        self.assertEqual(nobody.accounts[ACCOUNT_NAME].account_id, server_id)
        self.assertIn(SERVER_ONLY_NAME, own.accounts)
        self.assertIsNone(own.accounts[SERVER_ONLY_NAME])

    async def test_the_account_of_a_call_has_a_folder_of_its_own(self) -> None:
        user_id = await self.save_account(self.first_id, "user")

        call = await self.build_context(CallPurpose.DOWNLOAD, self.first_id)

        self.assertEqual(call.accounts[ACCOUNT_NAME].work_dir, get_account_dir(user_id))

    async def test_a_personal_call_gets_only_the_own_account_of_the_user_never_the_server_one(self) -> None:
        await self.save_account(None, "server")

        without_own = await self.build_context(CallPurpose.PERSONAL, self.first_id)
        user_id = await self.save_account(self.first_id, "user")
        with_own = await self.build_context(CallPurpose.PERSONAL, self.first_id)
        nobody = await self.build_context(CallPurpose.PERSONAL, None)

        self.assertIsNone(without_own.accounts[ACCOUNT_NAME])
        self.assertEqual(with_own.accounts[ACCOUNT_NAME].account_id, user_id)
        self.assertIsNone(nobody.accounts[ACCOUNT_NAME])

    async def test_a_meta_call_gets_no_account_and_the_settings_of_its_module(self) -> None:
        await self.save_account(None, "server")
        await self.save_account(self.first_id, "user")

        call = await self.build_context(CallPurpose.META, self.first_id)

        self.assertIsNone(call.accounts[ACCOUNT_NAME])
        self.assertEqual(call.settings, {})

    async def test_an_expired_account_counts_as_not_there(self) -> None:
        server_id = await self.save_account(None, "server")
        user_id = await self.save_account(self.first_id, "user")
        user_account = await self.find_account(user_id)
        async with session_factory() as session:
            await AccountService(session).save_expired(user_id, user_account.values_encrypted, "dead")

        download = await self.build_context(CallPurpose.DOWNLOAD, self.first_id)
        personal = await self.build_context(CallPurpose.PERSONAL, self.first_id)

        self.assertEqual(download.accounts[ACCOUNT_NAME].account_id, server_id)
        self.assertIsNone(personal.accounts[ACCOUNT_NAME])

    # endregion

    # region Blocks by account

    async def test_a_blocked_account_of_the_user_waits_and_does_not_jump_to_the_one_of_the_server(self) -> None:
        server_id = await self.save_account(None, "server")
        user_id = await self.save_account(self.first_id, REFUSED)

        work_id = await self.run_download_work(self.first_id)

        blocks = get_module_registry().blocks
        self.assertEqual(self.module.used_account_ids, [user_id])
        self.assertTrue(blocks.is_module_blocked(MODULE_NAME, user_id))
        self.assertIsNone(blocks.find_block(MODULE_NAME, server_id))
        work = await self.find_work(work_id)
        self.assertGreater(work.run_at, utc_now() + timedelta(minutes=30))

        # The work comes again: it is not called, and it does not look at the account of the server
        await get_download_worker().run_work(work_id)
        self.assertEqual(self.module.used_account_ids, [user_id])

    async def test_two_accounts_of_one_module_are_blocked_apart(self) -> None:
        first_account_id = await self.save_account(self.first_id, REFUSED)
        second_account_id = await self.save_account(self.second_id, "fine")

        await self.run_download_work(self.first_id)
        second_work_id = await self.run_download_work(self.second_id)

        blocks = get_module_registry().blocks
        self.assertEqual(self.module.used_account_ids, [first_account_id, second_account_id])
        self.assertTrue(blocks.is_module_blocked(MODULE_NAME, first_account_id))
        self.assertIsNone(blocks.find_block(MODULE_NAME, second_account_id))
        self.assertIsNone((await self.find_work(second_work_id)).run_at)

    async def test_the_block_of_a_download_without_account_is_the_one_of_no_account(self) -> None:
        self.module.used_account_ids.clear()
        await self.run_download_work(None)
        self.assertEqual(self.module.used_account_ids, [None])

    async def test_the_status_of_the_works_says_whose_account_is_blocked(self) -> None:
        server_id = await self.save_account(None, REFUSED)
        user_id = await self.save_account(self.first_id, REFUSED)
        await self.run_download_work(self.first_id)
        await self.run_download_work(self.second_id)

        async with session_factory() as session:
            status = await WorkerStatusService(session).build_status([get_download_worker()])

        blocks = status["workers"][0]["blocks"]
        owner_by_account_id = {}
        for block in blocks:
            owner_by_account_id[block["account_id"]] = block["account_owner"]
        self.assertEqual(owner_by_account_id, {user_id: "first", server_id: None})

    async def test_connecting_an_account_wakes_the_waiting_works_and_keeps_the_other_blocks(self) -> None:
        server_id = await self.save_account(None, REFUSED)
        user_id = await self.save_account(self.first_id, REFUSED)
        user_work_id = await self.run_download_work(self.first_id)
        server_work_id = await self.run_download_work(self.second_id)
        blocks = get_module_registry().blocks
        self.assertTrue(blocks.is_module_blocked(MODULE_NAME, user_id))
        self.assertTrue(blocks.is_module_blocked(MODULE_NAME, server_id))

        answer = await self.connect("first", "user", "fine")

        self.assertEqual(answer.json()["id"], user_id)
        self.assertFalse(blocks.is_module_blocked(MODULE_NAME, user_id))
        self.assertTrue(blocks.is_module_blocked(MODULE_NAME, server_id))
        for work_id in (user_work_id, server_work_id):
            work = await self.find_work(work_id)
            self.assertLessEqual(work.run_at, utc_now())

        # Each work chooses its account again: the one of the user goes on, the one of the server waits again
        await get_download_worker().run_work(user_work_id)
        await get_download_worker().run_work(server_work_id)
        self.assertIsNone((await self.find_work(user_work_id)).run_at)
        work = await self.find_work(server_work_id)
        self.assertGreater(work.run_at, utc_now() + timedelta(minutes=30))

    async def test_unblocking_an_account_by_hand_takes_the_account_id(self) -> None:
        user_id = await self.save_account(self.first_id, REFUSED)
        await self.run_download_work(self.first_id)
        blocks = get_module_registry().blocks
        await self.log_in("admin")

        no_account_body = {
            "module": MODULE_NAME,
            "account_id": None,
        }
        user_body = {
            "module": MODULE_NAME,
            "account_id": user_id,
        }
        missing = await self.client.post("/works/unblock", json=no_account_body)
        done = await self.client.post("/works/unblock", json=user_body)

        self.assertEqual(missing.status_code, 404)
        self.assertEqual(done.status_code, 200)
        self.assertFalse(blocks.is_module_blocked(MODULE_NAME, user_id))

    # endregion

    # region Renewing

    async def test_a_due_account_is_renewed_and_its_next_renew_is_set(self) -> None:
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))

        self.assertTrue(await AccountWorker().renew_account(account_id))

        account = await self.find_account(account_id)
        await self.assert_secret(account_id, "one+")
        self.assertEqual(account.status, AccountStatus.CONNECTED)
        self.assertIsNone(account.last_error)
        self.assertGreater(account.renew_at, utc_now() + timedelta(minutes=30))

    async def test_a_dead_session_leaves_the_account_expired(self) -> None:
        FakeAccount.renew_mode = RENEW_EXPIRED
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))

        await AccountWorker().renew_account(account_id)

        account = await self.find_account(account_id)
        self.assertEqual(account.status, AccountStatus.EXPIRED)
        self.assertEqual(account.last_error, "The session is dead")
        self.assertIsNone(account.renew_at)
        await self.assert_secret(account_id, "one")

    async def test_a_temporary_failure_keeps_the_account_and_tries_again_in_an_hour(self) -> None:
        FakeAccount.renew_mode = RENEW_TEMPORARY
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))

        await AccountWorker().renew_account(account_id)

        account = await self.find_account(account_id)
        self.assertEqual(account.status, AccountStatus.CONNECTED)
        self.assertEqual(account.last_error, "The service did not answer")
        self.assertGreater(account.renew_at, utc_now() + timedelta(minutes=50))
        self.assertLess(account.renew_at, utc_now() + timedelta(minutes=70))

    async def test_a_renew_that_ends_after_a_reconnect_saves_nothing_over_it(self) -> None:
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))
        FakeAccount.renew_hold = asyncio.Event()
        task = asyncio.create_task(AccountWorker().renew_account(account_id))
        await asyncio.wait_for(FakeAccount.renew_entered.wait(), TIMEOUT_SECONDS)

        await self.save_account(self.first_id, "new")
        FakeAccount.renew_hold.set()
        await asyncio.wait_for(task, TIMEOUT_SECONDS)

        await self.assert_secret(account_id, "new")

    async def test_a_renew_that_ends_after_the_account_was_deleted_saves_nothing(self) -> None:
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))
        FakeAccount.renew_hold = asyncio.Event()
        task = asyncio.create_task(AccountWorker().renew_account(account_id))
        await asyncio.wait_for(FakeAccount.renew_entered.wait(), TIMEOUT_SECONDS)

        async with session_factory() as session:
            await AccountService(session).delete_account(self.first_id, ACCOUNT_NAME)
        FakeAccount.renew_hold.set()
        await asyncio.wait_for(task, TIMEOUT_SECONDS)

        self.assertIsNone(await self.find_account(account_id))

    async def test_an_account_is_never_renewed_twice_at_once(self) -> None:
        account_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))
        worker = AccountWorker()
        FakeAccount.renew_hold = asyncio.Event()
        first = asyncio.create_task(worker.renew_account(account_id))
        await asyncio.wait_for(FakeAccount.renew_entered.wait(), TIMEOUT_SECONDS)

        second_was_renewed = await worker.renew_account(account_id)
        FakeAccount.renew_hold.set()
        first_was_renewed = await asyncio.wait_for(first, TIMEOUT_SECONDS)

        self.assertFalse(second_was_renewed)
        self.assertTrue(first_was_renewed)
        self.assertEqual(FakeAccount.renew_ids, [account_id])

    async def test_the_worker_renews_the_due_accounts_of_the_running_modules_and_sleeps_until_the_next(self) -> None:
        due_id = await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))
        later_id = await self.save_account(self.second_id, "two", utc_now() + timedelta(hours=3))

        seconds = await AccountWorker().renew_due_accounts()

        self.assertEqual(FakeAccount.renew_ids, [due_id])
        await self.assert_secret(later_id, "two")
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, 3600 * 3)

    async def test_the_accounts_of_a_module_that_is_off_are_not_renewed(self) -> None:
        await self.save_account(self.first_id, "one", utc_now() - timedelta(minutes=1))
        await get_module_registry().stop_module(self.loaded)

        seconds = await AccountWorker().renew_due_accounts()

        self.assertEqual(FakeAccount.renew_ids, [])
        self.assertIsNone(seconds)

    async def test_the_worker_removes_the_folders_that_have_no_account(self) -> None:
        kept_id = await self.save_account(self.first_id, "one")
        get_account_dir(kept_id).mkdir(parents=True)
        get_account_dir(kept_id + 100).mkdir(parents=True)

        await AccountWorker().renew_due_accounts()

        self.assertTrue(get_account_dir(kept_id).is_dir())
        self.assertFalse(get_account_dir(kept_id + 100).exists())
        self.assertTrue(get_accounts_dir().is_dir())

    # endregion

    # region Personal calls

    async def test_the_suggestions_of_a_suggest_get_the_own_account_of_the_user_of_the_work(self) -> None:
        server_id = await self.save_account(None, "server")
        user_id = await self.save_account(self.first_id, "user")
        flow = SuggestFlow(session_factory, get_module_registry())
        await flow.ask_suggestions(self.module, [1], 3, self.first_id)
        await flow.ask_suggestions(self.module, [1], 3, self.second_id)
        await flow.ask_suggestions(self.module, [1], 3, None)

        used = []
        for call in self.module.personal_calls:
            account = call.accounts[ACCOUNT_NAME]
            if account is None:
                used.append(None)
            else:
                used.append(account.account_id)
        self.assertEqual(used, [user_id, None, None])
        self.assertNotIn(server_id, used)

    # endregion

    # region Who asked

    async def test_a_download_already_queued_is_not_queued_again_whoever_asks(self) -> None:
        first = await DownloadController().queue_download(type=SOURCE_TYPE, ref={}, hint=None,
                                                          user=self.build_caller(self.first_id))
        second = await DownloadController().queue_download(type=SOURCE_TYPE, ref={}, hint=None,
                                                           user=self.build_caller(self.second_id))

        self.assertTrue(first["queued"])
        self.assertFalse(second["queued"])
        async with session_factory() as session:
            works = (await session.scalars(select(Work).where(Work.type == WorkType.IMPORT))).all()
        self.assertEqual([work.payload["account_user_id"] for work in works], [self.first_id])

    async def test_a_source_keeps_the_user_that_added_it_and_the_client_cannot_forge_it(self) -> None:
        forged_source = make_source({})
        forged_source["user_id"] = self.second_id
        playlist_id = await self.save_playlist(self.first_id, [forged_source])
        source = (await self.find_sources(playlist_id))[0]
        self.assertEqual(source["user_id"], self.first_id)

        # The other editor saves the playlist again, sending the source with their own user: it keeps the first one
        forged = dict(source)
        forged["user_id"] = self.second_id
        await self.save_sources(self.second_id, playlist_id, [forged])
        self.assertEqual((await self.find_sources(playlist_id))[0]["user_id"], self.first_id)

        # A source the other editor adds is of the other editor
        other_ref = {
            "other": True,
        }
        await self.save_sources(self.second_id, playlist_id, [forged, make_source(other_ref)])
        sources = await self.find_sources(playlist_id)
        self.assertEqual([stored["user_id"] for stored in sources], [self.first_id, self.second_id])

    async def test_the_work_of_a_source_is_of_its_user_and_so_is_the_sync_asked_by_another_editor(self) -> None:
        playlist_id = await self.save_playlist(self.first_id, [make_source({})])
        source = (await self.find_sources(playlist_id))[0]
        async with session_factory() as session:
            work = await WorkService(session).find_open_source_work(source["id"], [])
        self.assertEqual(work.payload["account_user_id"], self.first_id)

        async with session_factory() as session:
            await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=source["id"],
                                                           session=session, user=self.build_caller(self.second_id))

        async with session_factory() as session:
            work = await WorkService(session).find_open_source_work(source["id"], [])
        self.assertEqual(work.payload["account_user_id"], self.first_id)

    async def test_a_source_whose_user_is_gone_syncs_with_no_account_of_a_user(self) -> None:
        playlist_id = await self.save_playlist(self.first_id, [make_source({})])
        source = (await self.find_sources(playlist_id))[0]
        async with session_factory() as session:
            await UserService(session).delete([self.first_id])

        async with session_factory() as session:
            await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=source["id"],
                                                           session=session, user=self.build_caller(self.second_id))

        async with session_factory() as session:
            work = await WorkService(session).find_open_source_work(source["id"], [])
        context = await self.build_context(CallPurpose.PERSONAL, work.payload["account_user_id"])
        self.assertIsNone(context.accounts[ACCOUNT_NAME])

    async def test_a_deleted_user_leaves_no_account_no_folder_and_works_without_user(self) -> None:
        account_id = await self.save_account(self.first_id, "one")
        get_account_dir(account_id).mkdir(parents=True)
        work_id = await self.save_download_work(self.first_id)

        async with session_factory() as session:
            await UserService(session).delete([self.first_id])
        await AccountWorker().renew_due_accounts()

        self.assertIsNone(await self.find_account(account_id))
        self.assertFalse(get_account_dir(account_id).exists())
        self.assertIsNotNone(await self.find_work(work_id))

    # endregion

    # region Playlist helpers

    def build_caller(self, user_id: int) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value, Permission.PLAYLISTS_CREATE.value]
        return User(id=user_id, name="caller", password="test", permissions=permissions)

    async def save_playlist(self, user_id: int, sources: list[dict[str, Any]]) -> int:
        # Both users edit it, so a user can leave while the other keeps it
        first_user = {
            "user_id": self.first_id,
            "can_edit": True,
        }
        second_user = {
            "user_id": self.second_id,
            "can_edit": True,
        }
        item = {
            "users": [first_user, second_user],
            "name": "Playlist",
            "public": False,
            "sources": sources,
            "songs": [],
        }
        async with session_factory() as session:
            saved = await PlaylistController().save_models(items=[item], session=session, user=self.build_caller(user_id))
        return saved[0]["id"]

    async def find_sources(self, playlist_id: int) -> list[dict[str, Any]]:
        async with session_factory() as session:
            playlists = await PlaylistService(session).find_by_ids([playlist_id])
        return playlists[0].sources

    async def save_sources(self, user_id: int, playlist_id: int, sources: list[dict[str, Any]]) -> None:
        item = {
            "id": playlist_id,
            "sources": sources,
        }
        async with session_factory() as session:
            await PlaylistController().save_models(items=[item], session=session, user=self.build_caller(user_id))

    # endregion


if __name__ == "__main__":
    unittest.main()
