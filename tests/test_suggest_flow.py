import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from ov_radio.controllers.http.system.work_controller import WorkController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.suggest_result import SuggestResult
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.account_service import AccountService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.testing.catalog_samples import create_artist, create_song
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.discover_worker import DiscoverWorker, get_discover_worker
from ov_radio.workers.pipelines.download_worker import DownloadWorker
from ov_radio.workers.pipelines.find_worker import FindWorker
from ov_radio.workers.pipelines.meta_worker import MetaWorker
from ov_radio.workers.pipelines.suggest_worker import SuggestWorker, get_suggest_worker

FIRST_SUGGESTER = "suggestone"
SECOND_SUGGESTER = "suggesttwo"
FINDER_NAME = "fakefinder"
FINDER_PROVIDER = "fakefinder.test"
FIRST_ACCOUNT_MODULE = "accountone"
SECOND_ACCOUNT_MODULE = "accounttwo"
# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5


def build_wanted(title: str, artist: str, external_ids: list[SongExternalId] | None = None) -> SongHint:
    # A song in memory, never saved, as a suggest module answers it
    hint = SongHint(
        title=title,
        artists=[artist],
        duration=200,
    )
    if external_ids is not None:
        hint.external_ids = external_ids
    return hint


class FakeSuggestModule(Module):
    # Answers the wanted songs it was given for the titles of the seeds, in the order of the seeds, or fails; on_suggest
    # runs before it answers
    def __init__(self) -> None:
        self.answers: dict[str, list[SongHint]] = {}
        self.failure: str | None = None
        self.seeds: list[list[Song]] = []
        self.limits: list[int] = []
        self.on_suggest: Callable[[list[Song]], Awaitable[None]] | None = None

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        song_by_id = {}
        for song in await SongService(context.session).find_by_ids(seed_ids):
            song_by_id[song.id] = song
        seeds = []
        for seed_id in seed_ids:
            seeds.append(song_by_id[seed_id])
        self.seeds.append(seeds)
        self.limits.append(limit)
        if self.on_suggest is not None:
            await self.on_suggest(seeds)
        if self.failure is not None:
            raise RuntimeError(self.failure)
        hints = []
        for seed in seeds:
            hints.extend(self.answers.get(seed.title, []))
        return hints


class FakeFirstAccount(ExternalAccount):
    # The account of the user for the service of the first module; the server may have one too
    NAME = "firstaccount"
    SCOPES = (AccountScope.SERVER, AccountScope.USER)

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
        self.values = values

    async def renew(self) -> None:
        pass

    def get_renew_at(self) -> Any:
        return utc_now() + timedelta(hours=1)


class FakeSecondAccount(FakeFirstAccount):
    # The same for the service of the second module
    NAME = "secondaccount"


class FakeAccountSuggestModule(FakeSuggestModule):
    # A suggest module that has an account type: it remembers the id of the account each call got, None when it got none
    ACCOUNT_NAME = ""

    def __init__(self) -> None:
        super().__init__()
        self.account_ids: list[int | None] = []

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        account = context.accounts[self.ACCOUNT_NAME]
        account_id = None
        if account is not None:
            account_id = account.account_id
        self.account_ids.append(account_id)
        return await super().suggest_songs(seed_ids, limit, context)


class FakeFirstAccountModule(FakeAccountSuggestModule):
    ACCOUNTS = (FakeFirstAccount,)
    ACCOUNT_NAME = FakeFirstAccount.NAME


class FakeSecondAccountModule(FakeAccountSuggestModule):
    ACCOUNTS = (FakeSecondAccount,)
    ACCOUNT_NAME = FakeSecondAccount.NAME


class FakeFinderModule(Module):
    # A module that finds songs, only to be one: it finds nothing, and remembers the titles it was asked for
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        for hint in hints:
            self.asked.append(hint.title)
        return []


class TestSuggestFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.first = FakeSuggestModule()
        self.second = FakeSuggestModule()
        self.finder = FakeFinderModule()
        # The module the discover is asked with
        self.module_name = FIRST_SUGGESTER
        self.loaded_modules = [
            self.add_module(FIRST_SUGGESTER, self.first),
            self.add_module(SECOND_SUGGESTER, self.second),
            self.add_module(FINDER_NAME, self.finder),
        ]
        for loaded in self.loaded_modules:
            await get_module_registry().start_module(loaded)
        await self.register_settings()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id
            editor = {
                "user_id": user.id,
                "can_edit": True,
            }
            radio = {
                "name": "Mix",
                "users": [editor],
            }
            radios = await RadioService(session).save([radio])
            self.radio_id = radios[0].id
        self.artist_id = await create_artist("Ada")

    # region Helpers

    async def add_to_queue(self, title: str, origin: int = RadioSongOrigin.HAND) -> int:
        song_id = await create_song(title, self.artist_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], origin)
        return song_id

    async def run_suggest(self, seed_ids: list[int], limit: int = 50, account_user_id: int | None = None) -> Work:
        # A suggest of the module of the test, run by its worker as a child would be, read back with its result
        item = {
            "type": WorkType.SUGGEST,
            "payload": {
                "module": self.module_name,
                "seed_ids": seed_ids,
                "limit": limit,
                "account_user_id": account_user_id,
            },
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        await get_suggest_worker().run_work(works[0].id)
        return await self.find_work(works[0].id)

    async def find_work(self, work_id: int) -> Work:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        return works[0]

    async def queue_discover(self, count: int = 5, suggest_account_user_id: int | None = None,
                             account_user_id: int | None = None) -> bool:
        return await get_discover_worker().queue_discover(self.radio_id, count, self.module_name,
                                                          suggest_account_user_id, account_user_id)

    async def list_discovers(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_open_works_by_radio_ids(WorkType.ADD_DISCOVER, [self.radio_id])

    def read_titles(self, work: Work) -> list[str]:
        titles = []
        for hint in SuggestResult.from_payload(work.result).hints:
            titles.append(hint.title)
        return titles

    # endregion

    # region Suggestions

    async def test_only_the_module_of_the_work_is_asked_with_its_seeds_and_limit_and_answers_in_its_order(self) -> None:
        seed_id = await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted("One", "Zed"), build_wanted("Two", "Zed")]
        self.second.answers["Seed"] = [build_wanted("Never", "Zed")]

        work = await self.run_suggest([seed_id], 7)

        self.assertEqual(self.read_titles(work), ["One", "Two"])
        self.assertEqual(self.first.limits, [7])
        self.assertEqual(self.first.seeds[0][0].id, seed_id)
        self.assertEqual(self.second.seeds, [])
        self.assertIsNone(work.run_at)
        self.assertIsNone(work.last_error)

    async def test_a_song_suggested_twice_comes_back_once_by_its_title_and_first_artist(self) -> None:
        seed_id = await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [
            build_wanted("One", "Zed"),
            build_wanted("ONE", "zed"),
            build_wanted("One", "Ann"),
        ]

        work = await self.run_suggest([seed_id])

        self.assertEqual(self.read_titles(work), ["One", "One"])

    async def test_a_module_that_fails_fails_the_work_for_a_retry_and_no_other_module_is_asked(self) -> None:
        seed_id = await self.add_to_queue("Seed")
        self.first.failure = "The service broke"

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.run_suggest([seed_id])

        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "The service broke")
        self.assertGreater(work.run_at, utc_now())
        self.assertIsNone(work.ended_at)
        self.assertEqual(self.second.seeds, [])

    async def test_without_its_module_running_the_work_waits_for_it_and_its_start_wakes_it(self) -> None:
        seed_id = await self.add_to_queue("Seed")
        await get_module_registry().stop_module(self.loaded_modules[0])

        work = await self.run_suggest([seed_id])

        self.assertEqual(work.run_at, PARKED_RUN_AT)
        self.assertEqual(work.attempts, 0)
        await get_module_registry().start_module(self.loaded_modules[0])
        await get_suggest_worker().unpark_works()
        self.assertLessEqual((await self.find_work(work.id)).run_at, utc_now())

    # endregion

    # region Discover

    async def test_a_radio_without_songs_of_its_own_is_refused(self) -> None:
        for account_user_id in (None, self.user_id):
            with self.assertRaisesRegex(InvalidInputError, "The radio has no songs of its own to discover from"):
                await self.queue_discover(5, account_user_id)
        await self.add_to_queue("Only discovered", RadioSongOrigin.DISCOVERED)
        with self.assertRaisesRegex(InvalidInputError, "The radio has no songs of its own to discover from"):
            await self.queue_discover()
        self.assertEqual(await self.list_discovers(), [])

    async def test_a_module_that_is_off_is_refused_though_another_one_is_running(self) -> None:
        await self.add_to_queue("Seed")
        await get_module_registry().stop_module(self.loaded_modules[0])

        # Asked by its name, and as the default one
        for module_name in (FIRST_SUGGESTER, None):
            self.module_name = module_name
            with self.assertRaisesRegex(InvalidInputError, "suggestone is not a running module that suggests songs"):
                await self.queue_discover()
        self.assertEqual(await self.list_discovers(), [])

    async def test_a_discover_carries_its_radio_count_module_account_users_and_the_default_module(self) -> None:
        await self.add_to_queue("Seed")
        self.module_name = None

        self.assertTrue(await self.queue_discover(4, None, self.user_id))

        discovers = await self.list_discovers()
        expected_payload = {
            "radio_id": self.radio_id,
            "count": 4,
            "module": FIRST_SUGGESTER,
            "suggest_account_user_id": None,
            "account_user_id": self.user_id,
        }
        self.assertEqual(discovers[0].payload, expected_payload)
        self.assertIsNone(discovers[0].parent_id)

    async def test_while_a_discover_waits_another_is_not_queued(self) -> None:
        await self.add_to_queue("Seed")

        self.assertTrue(await self.queue_discover())
        self.assertFalse(await self.queue_discover())

        self.assertEqual(len(await self.list_discovers()), 1)

    async def test_the_queue_of_a_discover_wakes_its_worker_and_announces_the_radio(self) -> None:
        await self.add_to_queue("Seed")
        get_discover_worker().event.clear()
        messages = get_ws_hub().open_queue()
        self.addCleanup(get_ws_hub().close_queue, messages)

        await self.queue_discover()

        self.assertTrue(get_discover_worker().event.is_set())
        kinds = []
        while not messages.empty():
            message = messages.get_nowait()
            kinds.append((message["kind"], message["saved"]))
        self.assertIn(("radios", [self.radio_id]), kinds)

    # endregion

    # region Accounts

    async def start_account_modules(self) -> tuple[FakeAccountSuggestModule, FakeAccountSuggestModule]:
        first = FakeFirstAccountModule()
        second = FakeSecondAccountModule()
        for name, module in ((FIRST_ACCOUNT_MODULE, first), (SECOND_ACCOUNT_MODULE, second)):
            await get_module_registry().start_module(self.add_module(name, module))
        self.module_name = FIRST_ACCOUNT_MODULE
        return first, second

    async def connect_account(self, name: str, user_id: int | None) -> int:
        async with session_factory() as session:
            values = {
                "secret": "private-value",
            }
            account = await AccountService(session).connect_account(user_id, name, values, None)
        return account.id

    async def test_with_an_account_user_the_module_gets_the_account_of_the_user_for_its_service(self) -> None:
        first, second = await self.start_account_modules()
        first_id = await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        await self.connect_account(FakeSecondAccount.NAME, self.user_id)
        seed_id = await self.add_to_queue("Seed")

        await self.run_suggest([seed_id], 5, self.user_id)

        self.assertEqual(first.account_ids, [first_id])
        self.assertEqual(second.account_ids, [])

    async def test_without_an_account_user_no_module_gets_an_account_of_the_user(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        seed_id = await self.add_to_queue("Seed")

        await self.run_suggest([seed_id], 5, None)

        self.assertEqual(first.account_ids, [None])

    async def test_a_module_gets_no_account_when_the_user_only_has_one_of_another_service(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeSecondAccount.NAME, self.user_id)
        seed_id = await self.add_to_queue("Seed")

        await self.run_suggest([seed_id], 5, self.user_id)

        self.assertEqual(first.account_ids, [None])

    async def test_the_account_of_the_server_is_never_used_for_a_suggestion(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeFirstAccount.NAME, None)
        seed_id = await self.add_to_queue("Seed")

        await self.run_suggest([seed_id], 5, self.user_id)

        self.assertEqual(first.account_ids, [None])

    async def test_the_account_of_another_user_is_never_used(self) -> None:
        first, second = await self.start_account_modules()
        async with session_factory() as session:
            other = User(name="other", password="test")
            session.add(other)
            await session.commit()
            other_id = other.id
        await self.connect_account(FakeFirstAccount.NAME, other_id)
        seed_id = await self.add_to_queue("Seed")

        await self.run_suggest([seed_id], 5, self.user_id)

        self.assertEqual(first.account_ids, [None])

    # endregion

    # region Workers

    async def test_the_settings_of_the_workers_are_registered_with_their_defaults(self) -> None:
        keys = ("suggest.max_attempts", "suggest.is_paused", "find.max_attempts", "find.is_paused",
                "discover.max_attempts", "discover.parallel_works", "discover.is_paused", "radios.song_hours")
        async with session_factory() as session:
            setting_service = SettingService(session)
            values = {}
            for key in keys:
                values[key] = await setting_service.get_value(key)
        expected_values = {
            "suggest.max_attempts": 5,
            "suggest.is_paused": False,
            "find.max_attempts": 5,
            "find.is_paused": False,
            "discover.max_attempts": 5,
            "discover.parallel_works": 3,
            "discover.is_paused": False,
            "radios.song_hours": 24,
        }
        self.assertEqual(values, expected_values)

    async def test_each_worker_takes_its_own_types(self) -> None:
        self.assertEqual(SuggestWorker.WORK_TYPES, (WorkType.SUGGEST,))
        self.assertEqual(FindWorker.WORK_TYPES, (WorkType.FIND_SONG,))
        self.assertEqual(DiscoverWorker.WORK_TYPES, (WorkType.ADD_DISCOVER,))
        self.assertEqual(MetaWorker.WORK_TYPES, (WorkType.META,))
        download_types = (WorkType.SYNC_SOURCE, WorkType.DOWNLOAD, WorkType.SONG_DOWNLOAD, WorkType.IMPORT,
                          WorkType.RADIO_SOURCE)
        self.assertEqual(DownloadWorker.WORK_TYPES, download_types)
        await self.add_to_queue("Seed")
        await self.queue_discover()
        async with session_factory() as session:
            work_service = WorkService(session)
            self.assertIsNone(await work_service.find_next_due_work(list(DownloadWorker.WORK_TYPES), utc_now(), []))
            self.assertIsNone(await work_service.find_next_due_work(list(SuggestWorker.WORK_TYPES), utc_now(), []))
            found = await work_service.find_next_due_work(list(DiscoverWorker.WORK_TYPES), utc_now(), [])
        self.assertEqual(found.type, WorkType.ADD_DISCOVER)

    async def test_the_works_page_lists_every_worker_with_its_slots(self) -> None:
        await self.add_to_queue("Seed")
        await self.queue_discover()

        async with session_factory() as session:
            status = await WorkController().get_status(session=session)

        names = []
        for worker_status in status["workers"]:
            names.append((worker_status["name"], worker_status["parallel_works"]))
        self.assertEqual(names, [("download", 3), ("meta", 1), ("discover", 3), ("suggest", 3), ("find", 3)])
        discover_status = status["workers"][2]
        self.assertEqual(discover_status["queued_total"], 1)
        self.assertEqual(discover_status["queued"][0]["type"], "add_discover")
        self.assertEqual(discover_status["queued"][0]["radio_id"], self.radio_id)
        self.assertEqual(discover_status["queued"][0]["radio_name"], "Mix")

    # endregion
