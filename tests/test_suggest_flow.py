import ov_radio.testing.test_environment  # noqa: F401

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from ov_radio.controllers.http.system.work_controller import WorkController
from ov_radio.database import session_factory
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission, User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.suggest_flow import FIND_FACTOR, SEED_LIMIT
from ov_radio.services.crud.account_service import AccountService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, find_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.discover_queuer import DiscoverQueuer
from ov_radio.workers.pipelines.download_worker import DownloadWorker, get_download_worker
from ov_radio.workers.pipelines.find_worker import FindWorker, get_find_worker
from ov_radio.workers.pipelines.meta_worker import MetaWorker, get_meta_worker
from ov_radio.workers.pipelines.suggest_worker import SuggestWorker, get_suggest_worker
from ov_radio.workers.pipelines.worker_status_service import WorkerStatusService

FIRST_SUGGESTER = "suggestone"
SECOND_SUGGESTER = "suggesttwo"
FINDER_NAME = "fakefinder"
FINDER_PROVIDER = "fakefinder.test"
FIRST_ACCOUNT_MODULE = "accountone"
SECOND_ACCOUNT_MODULE = "accounttwo"
FLOW_LOGGER = "ov_radio.modules.pipelines.suggest_flow"
# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5
# How far from the expected time an expiry may be, since the test and the flow do not run at the same instant
TOLERANCE = timedelta(minutes=5)


def build_wanted(title: str, artist: str, external_ids: list[SongExternalId] | None = None) -> Song:
    # A temporary song, never saved, as a suggest module answers it
    hint = {
        "title": title,
        "artists": [artist],
    }
    return Song(title=title, duration=200, info_hint=hint, external_ids=external_ids or [])


class FakeSuggestModule(Module):
    # Answers the wanted songs it was given for the title of the seed, or fails; on_suggest runs before it answers
    def __init__(self) -> None:
        self.answers: dict[str, list[Song]] = {}
        self.failure: str | None = None
        self.seeds: list[Song] = []
        self.limits: list[int] = []
        self.on_suggest: Callable[[Song], Awaitable[None]] | None = None

    async def suggest_songs(self, seed: Song, limit: int, call: ModuleCall) -> list[Song]:
        self.seeds.append(seed)
        self.limits.append(limit)
        if self.on_suggest is not None:
            await self.on_suggest(seed)
        if self.failure is not None:
            raise RuntimeError(self.failure)
        return list(self.answers.get(seed.title, []))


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

    async def suggest_songs(self, seed: Song, limit: int, call: ModuleCall) -> list[Song]:
        account = call.accounts[self.ACCOUNT_NAME]
        account_id = None
        if account is not None:
            account_id = account.account_id
        self.account_ids.append(account_id)
        return await super().suggest_songs(seed, limit, call)


class FakeFirstAccountModule(FakeAccountSuggestModule):
    ACCOUNTS = (FakeFirstAccount,)
    ACCOUNT_NAME = FakeFirstAccount.NAME


class FakeSecondAccountModule(FakeAccountSuggestModule):
    ACCOUNTS = (FakeSecondAccount,)
    ACCOUNT_NAME = FakeSecondAccount.NAME


class FakeFinderModule(Module):
    # Finds a wanted song by its title: the one the library has, else a new one saved with the expiry it is given. It
    # does not find the titles of missing, fails for the ones of failing, and on_find runs before it looks
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.missing: set[str] = set()
        self.failing: set[str] = set()
        self.on_find: Callable[[Song], Awaitable[None]] | None = None

    async def find_song(self, wanted: Song, expires_at: Any, call: ModuleCall) -> Song | None:
        self.asked.append(wanted.title)
        if self.on_find is not None:
            await self.on_find(wanted)
        if wanted.title in self.failing:
            raise RuntimeError("The finder broke")
        if wanted.title in self.missing:
            return None
        songs = await SongService(call.session).find_songs_by_external_ids(FINDER_PROVIDER, "id", [wanted.title])
        if songs:
            return songs[0]
        item = {
            "title": wanted.title,
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "file_status": FileStatus.PLACED,
            "info_status": InfoStatus.PENDING,
            "duration": wanted.duration,
            "expires_at": expires_at,
            "external_ids": [make_external_id(FINDER_PROVIDER, "id", wanted.title)],
        }
        saved = await SongService(call.session).save([item])
        return saved[0]

    async def list_found_songs(self, wanted: Song, call: ModuleCall) -> list[Song]:
        raise NotImplementedError

    async def add_found_song(self, found: Song, call: ModuleCall) -> Song:
        raise NotImplementedError


class SignalingEvent(asyncio.Event):
    # Tells the test each time the loop of a worker goes to sleep, so the test does not need to sleep
    def __init__(self, waiting: asyncio.Event) -> None:
        super().__init__()
        self.waiting = waiting

    async def wait(self) -> bool:
        self.waiting.set()
        return await super().wait()


class TestSuggestFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.first = FakeSuggestModule()
        self.second = FakeSuggestModule()
        self.finder = FakeFinderModule()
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
        self.loop_task: asyncio.Task | None = None

    # region Helpers

    def build_caller(self) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    async def add_to_queue(self, title: str, origin: int = RadioSongOrigin.HAND, artist_id: int | None = None) -> int:
        if artist_id is None:
            artist_id = self.artist_id
        song_id = await create_song(title, artist_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], origin)
        return song_id

    async def queue_discover(self, count: int = 50, account_user_id: int | None = None) -> dict[str, Any]:
        # What the route and the automatic discover share: the queuer, for the user of the test
        async with session_factory() as session:
            queued = await DiscoverQueuer(session).queue_discover(self.radio_id, count, account_user_id, self.user_id)
        return {"queued": queued}

    async def list_radio_works(self, work_type: int) -> list[Work]:
        async with session_factory() as session:
            works = await WorkService(session).find_works_by_radio_ids([self.radio_id])
        found = []
        for work in works:
            if work.type == work_type:
                found.append(work)
        return found

    async def find_suggest_work(self) -> Work | None:
        works = await self.list_radio_works(WorkType.SUGGEST)
        if not works:
            return None
        return works[0]

    async def list_find_titles(self) -> list[str]:
        titles = []
        for work in await self.list_radio_works(WorkType.FIND_SONG):
            titles.append(work.payload["wanted"]["title"])
        return titles

    async def run_suggest_work(self, count: int = 50, account_user_id: int | None = None) -> None:
        # Queues the discover and runs its suggest work, as the worker does
        self.assertEqual(await self.queue_discover(count, account_user_id), {"queued": True})
        work = await self.find_suggest_work()
        await get_suggest_worker().run_work(work.id)

    async def list_queue(self, origin: int | None = None) -> list[str]:
        async with session_factory() as session:
            rows, next_cursor, total = await RadioService(session).list_songs(self.radio_id, None, 500)
        titles = []
        for song, entry_origin in rows:
            if origin is None or entry_origin == origin:
                titles.append(song.title)
        return titles

    async def stop_suggesters(self) -> None:
        await get_module_registry().stop_module(self.loaded_modules[0])
        await get_module_registry().stop_module(self.loaded_modules[1])

    async def stop_loop(self) -> None:
        if self.loop_task is None:
            return
        self.loop_task.cancel()
        await asyncio.gather(self.loop_task, return_exceptions=True)

    async def start_loop(self, worker: SuggestWorker) -> asyncio.Event:
        # Runs the real loop; the returned event is set each time the loop goes to sleep
        waiting = asyncio.Event()
        worker.event = SignalingEvent(waiting)
        self.loop_task = asyncio.create_task(worker.run_worker())
        self.addAsyncCleanup(self.stop_loop)
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)
        return waiting

    # endregion

    # region Suggestions

    async def test_the_answers_are_mixed_one_of_each_module_in_turn_and_queued_as_finds_in_that_order(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted("Aone", "Zed"), build_wanted("Atwo", "Zed"), build_wanted("Athree", "Zed")]
        self.second.answers["Seed"] = [build_wanted("Bone", "Zed"), build_wanted("Btwo", "Zed")]

        await self.run_suggest_work()

        self.assertEqual(await self.list_find_titles(), ["Aone", "Bone", "Atwo", "Btwo", "Athree"])
        self.assertIsNone(await self.find_suggest_work())
        self.assertEqual(self.finder.asked, [])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])

    async def test_the_answers_of_every_seed_come_in_turn_before_the_second_song_of_any(self) -> None:
        await self.add_to_queue("Seed 1")
        await self.add_to_queue("Seed 2")
        for module, prefix in ((self.first, "a"), (self.second, "b")):
            module.answers["Seed 1"] = [build_wanted(prefix + "1x", "Zed"), build_wanted(prefix + "1y", "Zed")]
            module.answers["Seed 2"] = [build_wanted(prefix + "2x", "Zed")]

        await self.run_suggest_work()

        titles = await self.list_find_titles()
        self.assertEqual(sorted(titles[:4]), ["a1x", "a2x", "b1x", "b2x"])
        self.assertEqual(sorted(titles[4:]), ["a1y", "b1y"])

    async def test_a_repeated_song_and_the_ones_the_queue_has_are_dropped(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Existing", artist_id=await create_artist("Zed"))
        self.first.answers["Seed"] = [
            build_wanted("SEED", "ada"),
            build_wanted("existing", "ZED"),
            build_wanted("New", "Ada"),
            build_wanted("NEW", "ada"),
        ]
        self.second.answers["Seed"] = [build_wanted("new", "Ada"), build_wanted("Other", "Bob")]

        await self.run_suggest_work()

        self.assertEqual(await self.list_find_titles(), ["new", "Other"])

    async def test_the_seeds_are_random_songs_of_the_user_and_the_sources_and_at_most_the_limit(self) -> None:
        for number in range(SEED_LIMIT + 3):
            await self.add_to_queue(f"Seed {number}", RadioSongOrigin.SOURCE if number % 2 else RadioSongOrigin.HAND)
        await self.add_to_queue("Discovered", RadioSongOrigin.DISCOVERED)

        await self.run_suggest_work(7)

        seeds = self.first.seeds
        self.assertEqual(len(seeds), SEED_LIMIT)
        self.assertEqual(len(set(seed.title for seed in seeds)), SEED_LIMIT)
        for seed in seeds:
            self.assertTrue(seed.title.startswith("Seed "))
            self.assertIsNone(seed.id)
            expected_hint = {
                "title": seed.title,
                "artists": ["Ada"],
            }
            self.assertEqual(seed.info_hint, expected_hint)
        self.assertEqual([seed.title for seed in self.second.seeds], [seed.title for seed in seeds])
        self.assertEqual(self.first.limits, [7] * SEED_LIMIT)

    async def test_the_seed_carries_its_external_ids_for_the_module_to_know_it(self) -> None:
        song_id = await create_song("Seed", self.artist_id, external_ids=[make_external_id("youtube.com", "id", "abc")])
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], RadioSongOrigin.HAND)

        await self.run_suggest_work()

        seed = self.first.seeds[0]
        self.assertEqual([(item.provider, item.key_type, item.external_id) for item in seed.external_ids],
                         [("youtube.com", "id", "abc")])

    # endregion

    # region Find works

    async def test_it_queues_at_most_twice_the_missing_songs_in_one_save_and_wakes_the_find_worker(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted(f"w{number}", "Zed") for number in range(1, 8)]
        get_find_worker().event.clear()

        await self.run_suggest_work(2)

        self.assertEqual(FIND_FACTOR, 2)
        self.assertEqual(await self.list_find_titles(), ["w1", "w2", "w3", "w4"])
        works = await self.list_radio_works(WorkType.FIND_SONG)
        self.assertEqual(len(set(work.run_at for work in works)), 1)
        self.assertTrue(get_find_worker().event.is_set())

    async def test_a_find_work_carries_the_radio_the_target_the_user_and_the_wanted_song(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Old", RadioSongOrigin.DISCOVERED)
        external_id = SongExternalId(provider="youtube.com", key_type="id", external_id="abc", source="youtube")
        self.first.answers["Seed"] = [build_wanted("Aone", "Zed", [external_id])]

        await self.run_suggest_work(5)

        work = (await self.list_radio_works(WorkType.FIND_SONG))[0]
        expected_wanted = {
            "title": "Aone",
            "variant": None,
            "duration": 200,
            "info_hint": {
                "title": "Aone",
                "artists": ["Zed"],
            },
            "external_ids": [
                {
                    "provider": "youtube.com",
                    "key_type": "id",
                    "external_id": "abc",
                    "source": "youtube",
                },
            ],
        }
        expected_payload = {
            "radio_id": self.radio_id,
            "target": 6,
            "wanted": expected_wanted,
        }
        self.assertEqual(work.payload, expected_payload)
        self.assertEqual(work.radio_id, self.radio_id)
        self.assertEqual(work.user_id, self.user_id)
        self.assertLessEqual(work.run_at, utc_now())

    async def test_without_anything_wanted_no_find_is_queued(self) -> None:
        await self.add_to_queue("Seed")

        await self.run_suggest_work()

        self.assertEqual(await self.list_find_titles(), [])
        self.assertIsNone(await self.find_suggest_work())

    async def test_the_target_is_the_discovered_songs_the_queue_has_plus_the_size(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Old 1", RadioSongOrigin.DISCOVERED)
        await self.add_to_queue("Old 2", RadioSongOrigin.DISCOVERED)

        await self.queue_discover(7)

        work = await self.find_suggest_work()
        expected_payload = {
            "radio_id": self.radio_id,
            "target": 9,
            "account_user_id": None,
        }
        self.assertEqual(work.payload, expected_payload)
        self.assertEqual(work.radio_id, self.radio_id)

    async def test_the_account_user_goes_in_the_payload_of_the_work_and_the_work_is_made_for_the_user_asking(self) -> None:
        await self.add_to_queue("Seed")
        async with session_factory() as session:
            other = User(name="account owner", password="test")
            session.add(other)
            await session.commit()
            other_id = other.id

        await self.queue_discover(5, other_id)

        work = await self.find_suggest_work()
        self.assertEqual(work.payload["account_user_id"], other_id)
        self.assertEqual(work.user_id, self.user_id)

    async def test_a_target_already_reached_asks_nobody(self) -> None:
        await self.add_to_queue("Seed")
        await self.add_to_queue("Old", RadioSongOrigin.DISCOVERED)
        await self.queue_discover(1)
        work = await self.find_suggest_work()
        await self.add_to_queue("Newer", RadioSongOrigin.DISCOVERED)

        await get_suggest_worker().run_work(work.id)

        self.assertEqual(self.first.seeds, [])
        self.assertIsNone(await self.find_suggest_work())
        self.assertEqual(await self.list_find_titles(), [])

    async def test_a_retry_counts_the_discovered_songs_the_queue_has_already_against_the_target(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted(f"w{number}", "Zed") for number in range(1, 10)]
        await self.queue_discover(3)
        work = await self.find_suggest_work()
        await self.add_to_queue("Found meanwhile", RadioSongOrigin.DISCOVERED)

        await get_suggest_worker().run_work(work.id)

        self.assertEqual(self.first.limits, [2])
        self.assertEqual(await self.list_find_titles(), ["w1", "w2", "w3", "w4"])

    # endregion

    # region Failures

    async def test_a_module_that_fails_is_logged_and_the_others_go_on(self) -> None:
        await self.add_to_queue("Seed")
        self.first.failure = "The service is down"
        self.second.answers["Seed"] = [build_wanted("Bone", "Zed")]

        with self.assertLogs(FLOW_LOGGER, level="WARNING") as logs:
            await self.run_suggest_work()

        self.assertIn("suggestone could not suggest songs after Seed: The service is down", logs.output[0])
        self.assertEqual(await self.list_find_titles(), ["Bone"])
        self.assertIsNone(await self.find_suggest_work())

    async def test_when_every_module_fails_the_work_fails(self) -> None:
        await self.add_to_queue("Seed")
        self.first.failure = "down"
        self.second.failure = "also down"

        with self.assertLogs("ov_radio", level="WARNING"):
            await self.run_suggest_work()

        work = await self.find_suggest_work()
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "Every suggestion failed: suggestone: down; suggesttwo: also down")
        self.assertEqual(await self.list_find_titles(), [])

    async def test_a_radio_deleted_in_the_middle_ends_the_work_quietly(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted(title, "Zed") for title in ("w1", "w2", "w3")]

        async def delete_the_radio(seed: Song) -> None:
            async with session_factory() as session:
                await RadioService(session).delete([self.radio_id])

        self.first.on_suggest = delete_the_radio
        await self.queue_discover()
        work = await self.find_suggest_work()

        with self.assertNoLogs("ov_radio", level="WARNING"):
            await get_suggest_worker().run_work(work.id)

        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_by_ids([work.id]), [])
            self.assertEqual(await WorkService(session).find_works_by_radio_ids([self.radio_id]), [])
            self.assertEqual(await RadioService(session).find_plain_by_ids([self.radio_id]), [])

    async def test_a_radio_deleted_before_the_run_ends_the_work_quietly(self) -> None:
        await self.add_to_queue("Seed")
        await self.queue_discover()
        work = await self.find_suggest_work()
        async with session_factory() as session:
            await RadioService(session).delete([self.radio_id])

        with self.assertNoLogs("ov_radio", level="WARNING"):
            await get_suggest_worker().run_work(work.id)

        self.assertEqual(self.first.seeds, [])

    async def test_a_radio_without_songs_of_its_own_at_the_run_fails_for_good(self) -> None:
        song_id = await self.add_to_queue("Seed")
        await self.queue_discover()
        work = await self.find_suggest_work()
        async with session_factory() as session:
            await RadioService(session).remove_songs(self.radio_id, [song_id])

        with self.assertLogs("ov_radio", level="ERROR") as logs:
            await get_suggest_worker().run_work(work.id)

        self.assertIn(f"Radio {self.radio_id} has no songs of its own to discover from", logs.output[0])
        self.assertIsNone(await self.find_suggest_work())

    async def test_without_a_suggest_module_at_the_run_the_work_waits_for_it(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted("Aone", "Zed")]
        await self.queue_discover()
        work = await self.find_suggest_work()
        await self.stop_suggesters()

        await get_suggest_worker().run_work(work.id)

        parked = await self.find_suggest_work()
        self.assertEqual(parked.run_at, PARKED_RUN_AT)
        self.assertEqual(parked.attempts, 0)
        self.assertEqual(parked.last_error, "No running module suggests songs")

        for loaded in self.loaded_modules[:2]:
            await get_module_registry().start_module(loaded)
        await get_suggest_worker().unpark_works()
        self.assertLessEqual((await self.find_suggest_work()).run_at, utc_now())
        await get_suggest_worker().run_work(work.id)

        self.assertEqual(await self.list_find_titles(), ["Aone"])

    async def test_without_a_finder_module_at_the_run_the_work_waits_for_it(self) -> None:
        await self.add_to_queue("Seed")
        await self.queue_discover()
        work = await self.find_suggest_work()
        await get_module_registry().stop_module(self.loaded_modules[2])

        await get_suggest_worker().run_work(work.id)

        parked = await self.find_suggest_work()
        self.assertEqual(parked.run_at, PARKED_RUN_AT)
        self.assertEqual(parked.last_error, "No running module finds songs")

    # endregion

    # region Queueing

    async def test_a_radio_without_songs_of_its_own_is_refused(self) -> None:
        for account_user_id in (None, self.user_id):
            with self.assertRaisesRegex(InvalidInputError, "The radio has no songs of its own to discover from"):
                await self.queue_discover(5, account_user_id)
        await self.add_to_queue("Only discovered", RadioSongOrigin.DISCOVERED)
        for account_user_id in (None, self.user_id):
            with self.assertRaisesRegex(InvalidInputError, "The radio has no songs of its own to discover from"):
                await self.queue_discover(5, account_user_id)
        self.assertIsNone(await self.find_suggest_work())

    async def test_without_a_running_module_that_suggests_it_is_refused(self) -> None:
        await self.add_to_queue("Seed")
        await self.stop_suggesters()

        with self.assertRaisesRegex(InvalidInputError, "No running module suggests songs"):
            await self.queue_discover()
        self.assertIsNone(await self.find_suggest_work())

    async def test_while_a_suggest_waits_another_is_not_queued_and_the_work_is_a_suggest(self) -> None:
        await self.add_to_queue("Seed")

        self.assertEqual(await self.queue_discover(), {"queued": True})
        self.assertEqual(await self.queue_discover(), {"queued": False})

        works = await self.list_radio_works(WorkType.SUGGEST)
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].type, WorkType.SUGGEST)

    async def test_the_queue_of_the_discover_wakes_the_suggest_worker(self) -> None:
        await self.add_to_queue("Seed")
        get_suggest_worker().event.clear()

        await self.queue_discover()

        self.assertTrue(get_suggest_worker().event.is_set())

    # endregion

    # region Accounts

    async def start_account_modules(self) -> tuple[FakeAccountSuggestModule, FakeAccountSuggestModule]:
        first = FakeFirstAccountModule()
        second = FakeSecondAccountModule()
        for name, module in ((FIRST_ACCOUNT_MODULE, first), (SECOND_ACCOUNT_MODULE, second)):
            await get_module_registry().start_module(self.add_module(name, module))
        return first, second

    async def connect_account(self, name: str, user_id: int | None) -> int:
        async with session_factory() as session:
            values = {
                "secret": "private-value",
            }
            account = await AccountService(session).connect_account(user_id, name, values, None)
        return account.id

    async def test_with_an_account_user_each_module_gets_the_account_of_the_user_for_its_service(self) -> None:
        first, second = await self.start_account_modules()
        first_id = await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        second_id = await self.connect_account(FakeSecondAccount.NAME, self.user_id)
        await self.add_to_queue("Seed")

        await self.run_suggest_work(5, self.user_id)

        self.assertEqual(first.account_ids, [first_id])
        self.assertEqual(second.account_ids, [second_id])

    async def test_without_an_account_user_no_module_gets_an_account_of_the_user(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        await self.connect_account(FakeSecondAccount.NAME, self.user_id)
        await self.add_to_queue("Seed")

        await self.run_suggest_work(5, None)

        self.assertEqual(first.account_ids, [None])
        self.assertEqual(second.account_ids, [None])

    async def test_a_work_without_an_account_user_in_its_payload_asks_without_accounts(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        await self.connect_account(FakeSecondAccount.NAME, self.user_id)
        await self.add_to_queue("Seed")
        await self.queue_discover(5, self.user_id)
        work = await self.find_suggest_work()
        old_payload = {
            "radio_id": self.radio_id,
            "target": work.payload["target"],
        }
        async with session_factory() as session:
            item = {
                "id": work.id,
                "payload": old_payload,
            }
            await WorkService(session).save([item])

        await get_suggest_worker().run_work(work.id)

        self.assertEqual(first.account_ids, [None])
        self.assertEqual(second.account_ids, [None])

    async def test_a_user_with_an_account_for_one_service_only_gives_it_to_that_module(self) -> None:
        first, second = await self.start_account_modules()
        first_id = await self.connect_account(FakeFirstAccount.NAME, self.user_id)
        await self.add_to_queue("Seed")

        await self.run_suggest_work(5, self.user_id)

        self.assertEqual(first.account_ids, [first_id])
        self.assertEqual(second.account_ids, [None])

    async def test_the_account_of_the_server_is_never_used_for_a_suggestion(self) -> None:
        first, second = await self.start_account_modules()
        await self.connect_account(FakeFirstAccount.NAME, None)
        await self.connect_account(FakeSecondAccount.NAME, None)
        await self.add_to_queue("Seed")

        await self.run_suggest_work(5, self.user_id)

        self.assertEqual(first.account_ids, [None])
        self.assertEqual(second.account_ids, [None])

    async def test_the_account_of_another_user_is_never_used(self) -> None:
        first, second = await self.start_account_modules()
        async with session_factory() as session:
            other = User(name="other", password="test")
            session.add(other)
            await session.commit()
            other_id = other.id
        await self.connect_account(FakeFirstAccount.NAME, other_id)
        await self.add_to_queue("Seed")

        await self.run_suggest_work(5, self.user_id)

        self.assertEqual(first.account_ids, [None])

    # endregion

    # region Workers

    async def test_every_worker_reads_its_own_slots_from_its_own_setting(self) -> None:
        expected_defaults = [(DownloadWorker(), "downloads.parallel_works", 3), (MetaWorker(), "meta.parallel_works", 1),
                             (SuggestWorker(), "suggest.parallel_works", 3), (FindWorker(), "find.parallel_works", 3)]
        for worker, key, default in expected_defaults:
            self.assertEqual(worker.PARALLEL_KEY, key)
            self.assertEqual(await worker.read_parallel_works(), default)
        for number, (worker, key, default) in enumerate(expected_defaults):
            await self.save_setting(key, 10 + number)
        for number, (worker, key, default) in enumerate(expected_defaults):
            self.assertEqual(await worker.read_parallel_works(), 10 + number)

    async def test_the_settings_of_the_new_workers_are_registered_with_their_defaults(self) -> None:
        async with session_factory() as session:
            setting_service = SettingService(session)
            values = {}
            for key in ("suggest.max_attempts", "suggest.is_paused", "find.max_attempts", "find.is_paused",
                        "radios.song_hours"):
                values[key] = await setting_service.get_value(key)
        expected_values = {
            "suggest.max_attempts": 5,
            "suggest.is_paused": False,
            "find.max_attempts": 5,
            "find.is_paused": False,
            "radios.song_hours": 24,
        }
        self.assertEqual(values, expected_values)

    async def test_each_worker_takes_its_own_types_and_the_downloads_never_take_the_suggests_or_the_finds(self) -> None:
        await self.add_to_queue("Seed")
        await self.queue_discover()

        self.assertEqual(SuggestWorker.WORK_TYPES, (WorkType.SUGGEST,))
        self.assertEqual(FindWorker.WORK_TYPES, (WorkType.FIND_SONG,))
        for work_type in (WorkType.SUGGEST, WorkType.FIND_SONG):
            self.assertNotIn(work_type, DownloadWorker.WORK_TYPES)
            self.assertNotIn(work_type, MetaWorker.WORK_TYPES)
        async with session_factory() as session:
            work_service = WorkService(session)
            self.assertIsNone(await work_service.find_next_due_work(list(DownloadWorker.WORK_TYPES), utc_now(), [], []))
            self.assertIsNone(await work_service.find_next_due_work(list(FindWorker.WORK_TYPES), utc_now(), [], []))
            found = await work_service.find_next_due_work(list(SuggestWorker.WORK_TYPES), utc_now(), [], [])
        self.assertEqual(found.type, WorkType.SUGGEST)

    async def test_the_works_page_lists_download_meta_suggest_and_find_each_with_its_slots(self) -> None:
        await self.add_to_queue("Seed")
        await self.queue_discover()

        async with session_factory() as session:
            status = await WorkerStatusService(session).build_status(WorkController().list_workers())

        names = [worker["name"] for worker in status["workers"]]
        self.assertEqual(names, ["download", "meta", "suggest", "find"])
        slots = [worker["parallel_works"] for worker in status["workers"]]
        self.assertEqual(slots, [3, 1, 3, 3])
        suggest_status = status["workers"][2]
        self.assertFalse(suggest_status["is_paused"])
        self.assertEqual(len(suggest_status["queued"]), 1)
        self.assertEqual(suggest_status["queued"][0]["type"], "suggest")
        self.assertEqual(suggest_status["queued"][0]["radio_id"], self.radio_id)
        self.assertEqual(suggest_status["queued"][0]["radio_name"], "Mix")
        self.assertEqual(status["workers"][3]["queued"], [])

    async def test_the_pause_of_the_suggest_and_of_the_find_worker_is_their_own(self) -> None:
        controller = WorkController()

        for name, worker_class, worker in (("suggest", SuggestWorker, get_suggest_worker()), ("find", FindWorker, get_find_worker())):
            answer = await controller.switch_pause(worker=name, is_paused=True)

            expected_answer = {
                "name": name,
                "is_paused": True,
            }
            self.assertEqual(answer, expected_answer)
            async with session_factory() as session:
                setting_service = SettingService(session)
                self.assertTrue(await setting_service.get_value(worker_class.PAUSED_KEY))
                self.assertFalse(await setting_service.get_value(DownloadWorker.PAUSED_KEY))
            self.assertTrue(worker.is_paused)
            self.assertFalse(get_download_worker().is_paused)
            self.assertFalse(get_meta_worker().is_paused)
            await controller.switch_pause(worker=name, is_paused=False)

    async def test_a_paused_worker_starts_nothing_and_a_pause_stops_the_running_suggest_and_keeps_its_row(self) -> None:
        await self.add_to_queue("Seed")
        self.first.answers["Seed"] = [build_wanted("w1", "Zed"), build_wanted("w2", "Zed")]
        started = asyncio.Event()
        gate = asyncio.Event()

        async def hold_the_first(seed: Song) -> None:
            started.set()
            await asyncio.wait_for(gate.wait(), TIMEOUT_SECONDS)

        self.first.on_suggest = hold_the_first
        worker = SuggestWorker()
        await worker.pause_worker()
        waiting = await self.start_loop(worker)
        self.assertTrue(worker.is_paused)

        await self.queue_discover()
        waiting.clear()
        worker.wake_worker()
        await asyncio.wait_for(waiting.wait(), TIMEOUT_SECONDS)
        self.assertEqual(worker.running_tasks, {})
        self.assertFalse(started.is_set())
        self.assertIsNotNone(await self.find_suggest_work())

        await worker.resume_worker()
        await asyncio.wait_for(started.wait(), TIMEOUT_SECONDS)
        self.assertEqual(len(worker.running_tasks), 1)
        await worker.pause_worker()

        self.assertEqual(worker.running_tasks, {})
        work = await self.find_suggest_work()
        self.assertEqual(work.attempts, 0)
        self.assertEqual(work.payload["target"], 50)
        self.assertEqual(await self.list_find_titles(), [])

        gate.set()
        await worker.resume_worker()
        for _ in range(100):
            if await self.find_suggest_work() is None:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(await self.list_find_titles(), ["w1", "w2"])

    # endregion
