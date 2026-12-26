import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.user_service import UserService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_artist, create_song, make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from tests.test_find_flow import SOURCE_NAME, FindingModule, SourceModule
from tests.test_suggest_flow import FINDER_NAME, FINDER_PROVIDER, FakeSuggestModule, build_wanted

SUGGESTER_NAME = "suggestone"
DOWNLOADER_NAME = "fakedownloader"
# How far from the expected time an expiry may be, since the test and the flow do not run at the same instant
TOLERANCE = timedelta(minutes=5)


class SongDownloaderModule(Module):
    # Downloads the songs that have an id of the finder: each one is PENDING at once, but the ones of failing_titles,
    # which fail
    EXTERNAL_KEYS = {
        FINDER_PROVIDER: {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                },
            },
        },
    }

    def __init__(self) -> None:
        self.downloaded: list[int] = []
        self.failing_titles: set[str] = set()

    async def download_songs(self, song_ids: list[int], context: ModuleContext) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(context.session)
        for song in await song_service.find_by_ids(song_ids):
            item = {
                "id": song.id,
                "file_status": FileStatus.PENDING,
            }
            if song.title in self.failing_titles:
                item["file_status"] = FileStatus.FAILED
            saved = await song_service.save([item])
            self.downloaded.append(song.id)
            yield saved[0], item["file_status"] == FileStatus.PENDING


class TwoSongsSourceModule(SourceModule):
    # Downloads a source into two songs, the one of its key and an extra one, as the source of a playlist does
    async def iterate_song(self, key: str, origin: int, hint: SongHint | None,
                           session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(session)
        for title in (key, key + " extra"):
            item = {
                "title": title,
                "origin": origin,
                "file_status": FileStatus.PLACED,
                "info_status": InfoStatus.PENDING,
                "external_ids": [make_external_id(FINDER_PROVIDER, "id", title)],
            }
            saved = await song_service.save([item])
            yield saved[0], True


class TestAddDiscover(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.suggester = FakeSuggestModule()
        self.finder = FindingModule()
        self.sourcer = SourceModule()
        self.downloader = SongDownloaderModule()
        self.loaded_modules = [
            self.add_module(SUGGESTER_NAME, self.suggester),
            self.add_module(FINDER_NAME, self.finder),
            self.add_module(SOURCE_NAME, self.sourcer),
            self.add_module(DOWNLOADER_NAME, self.downloader),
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
        self.ada_id = await create_artist("Ada")
        self.zed_id = await create_artist("Zed")

    # region Helpers

    async def add_to_queue(self, title: str, origin: int = RadioSongOrigin.HAND) -> int:
        song_id = await create_song(title, self.ada_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, [song_id], origin)
        return song_id

    async def create_library_song(self, title: str) -> int:
        # A song of the library a suggestion of it by title, artist and duration finds
        song_id = await create_song(title, self.zed_id)
        await save_song_values(song_id, {"duration": 200})
        return song_id

    def suggest(self, titles: list[str]) -> None:
        hints = []
        for title in titles:
            hints.append(build_wanted(title, "Zed"))
        self.suggester.answers["Seed"] = hints

    async def queue_discover(self, count: int) -> bool:
        return await get_discover_worker().queue_discover(self.radio_id, count, SUGGESTER_NAME, None, self.user_id)

    async def create_user(self, name: str) -> int:
        async with session_factory() as session:
            user = User(name=name, password="test")
            session.add(user)
            await session.commit()
            return user.id

    async def find_work(self, work_id: int) -> Work:
        async with session_factory() as session:
            return (await WorkService(session).find_by_ids([work_id]))[0]

    async def list_queue(self, origin: int | None = None) -> list[str]:
        async with session_factory() as session:
            rows, next_cursor, total = await RadioService(session).list_songs(self.radio_id, None, 500)
        titles = []
        for song, entry_origin in rows:
            if origin is None or entry_origin == origin:
                titles.append(song.title)
        return titles

    async def find_songs_by_title(self, titles: list[str]) -> list[Song]:
        songs = []
        async with session_factory() as session:
            song_service = SongService(session)
            for title in titles:
                for song in await song_service.find_songs_by_external_ids(FINDER_PROVIDER, "id", [title]):
                    songs.append(song)
        return songs

    async def find_discover(self) -> Work:
        # The first discover of the test, open or ended, with its result
        async with session_factory() as session:
            statement = select(Work.id).where(Work.type == WorkType.ADD_DISCOVER).order_by(Work.id).limit(1)
            discover_id = await session.scalar(statement)
            return (await WorkService(session).find_by_ids([discover_id]))[0]

    async def list_children(self, parent_id: int, work_type: int) -> list[Work]:
        async with session_factory() as session:
            children = await WorkService(session).find_child_works([parent_id])
        found = []
        for child in children:
            if child.type == work_type:
                found.append(child)
        return found

    async def find_ghosts(self) -> list[str] | None:
        # The titles the radio shows as ghosts, None when it does not discover
        async with session_factory() as session:
            states = await get_discover_worker().find_discover_states(session, [self.radio_id])
        if self.radio_id not in states:
            return None
        titles = []
        for hint in states[self.radio_id]:
            titles.append(hint.title)
        return titles

    async def run_discover_until_its_finds(self, count: int) -> Work:
        # The discover and its suggest, so that it waits for the finds of the songs
        self.assertTrue(await self.queue_discover(count))
        discover = await self.find_discover()
        await get_discover_worker().run_work(discover.id)
        suggest = (await self.list_children(discover.id, WorkType.SUGGEST))[0]
        await get_suggest_worker().run_work(suggest.id)
        await get_discover_worker().run_work(discover.id)
        return discover

    async def run_finds_and_queue_step(self, discover: Work) -> None:
        # The finds of the discover and its queue step: what is here goes to the queue, the rest waits for its imports
        for find in await self.list_children(discover.id, WorkType.FIND_SONG):
            await get_find_worker().run_work(find.id)
        await get_discover_worker().run_work(discover.id)

    # endregion

    # region The chain

    async def test_the_songs_found_go_to_the_end_of_the_queue_in_the_order_of_the_suggestions(self) -> None:
        seed_id = await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        self.suggest(["w1", "w2", "w3"])

        await self.queue_discover(3)
        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1", "w2", "w3"])
        self.assertEqual(self.suggester.seeds[0][0].id, seed_id)
        self.assertEqual(self.suggester.limits, [4])
        self.assertEqual(self.finder.asked, ["w2", "w3"])

        # The songs found elsewhere are new, REQUESTED until the module that downloads by their ids took them
        new_songs = await self.find_songs_by_title(["w2", "w3"])
        self.assertEqual(sorted(self.downloader.downloaded), sorted([new_songs[0].id, new_songs[1].id]))
        for song in new_songs:
            self.assertEqual(song.file_status, FileStatus.PENDING)
            info_hint = {
                "title": song.title,
                "artists": ["Zed"],
            }
            self.assertEqual(song.info_hint, info_hint)

        # The discover ended with the songs it added; its import downloaded the new ones and ran meta on them
        discover = await self.find_discover()
        self.assertEqual(discover.result, {"song_ids": [library_id, new_songs[0].id, new_songs[1].id]})
        imports = await self.list_children(discover.id, WorkType.IMPORT)
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0].payload["song_ids"], [new_songs[0].id, new_songs[1].id])
        self.assertEqual(len(await self.list_children(imports[0].id, WorkType.META)), 1)
        self.assertIsNone(await self.find_ghosts())

    async def test_a_new_song_is_temporary_and_a_song_of_the_library_is_left_alone(self) -> None:
        await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        self.suggest(["w1", "w2"])

        await self.queue_discover(2)
        await self.run_due_works()

        async with session_factory() as session:
            library_song = (await SongService(session).find_by_ids([library_id]))[0]
        self.assertIsNone(library_song.expires_at)
        new_song = (await self.find_songs_by_title(["w2"]))[0]
        expected_expiry = utc_now() + timedelta(hours=24)
        self.assertLess(abs(new_song.expires_at - expected_expiry), TOLERANCE)

    async def test_the_songs_of_the_queue_and_repeats_are_not_looked_for_and_twice_the_count_at_most(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["Seed", "a", "a", "b", "c", "d", "e", "f"])
        self.suggester.answers["Seed"][0] = build_wanted("Seed", "Ada")
        self.finder.missing.add("a")

        await self.queue_discover(2)
        await self.run_due_works()

        self.assertEqual(self.finder.asked, ["a", "b", "c", "d"])
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["b", "c"])

    async def test_the_radio_shows_what_it_looks_for_and_what_it_imports_until_the_songs_take_their_place(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1", "w2", "w3", "w4"])
        self.assertIsNone(await self.find_ghosts())

        discover = await self.run_discover_until_its_finds(2)

        # While it finds them, the first ones of the count are ghosts, and the radio says so
        self.assertEqual(await self.find_ghosts(), ["w1", "w2"])
        async with session_factory() as session:
            radios = await RadioService(session).find_by_ids([self.radio_id])
            caller = User(id=self.user_id, name="owner", password="test", permissions=[Permission.LIBRARY_VIEW.value])
            rows = await RadioController().serialize_radios(session, radios, caller)
        self.assertTrue(rows[0]["is_discovering"])
        ghost = {
            "title": "w1",
            "artists": ["Zed"],
            "album": None,
            "duration": 200,
        }
        self.assertEqual(rows[0]["discover_ghosts"][0], ghost)

        # Once the finds are done the songs are new: they wait for their import, which the ghosts show, and the radio
        # still discovers until the songs are in the queue
        await self.run_finds_and_queue_step(discover)
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        self.assertEqual(await self.find_ghosts(), ["w1", "w2"])
        self.assertIsNone((await self.find_discover()).ended_at)

        await self.run_due_works()
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1", "w2"])
        self.assertIsNone(await self.find_ghosts())

    async def test_while_a_discover_looks_for_or_imports_songs_another_is_refused_until_they_are_queued(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)
        self.assertFalse(await self.queue_discover(1))

        await self.run_finds_and_queue_step(discover)
        self.assertFalse(await self.queue_discover(1))

        await self.run_due_works()
        self.assertTrue(await self.queue_discover(1))

    async def test_a_found_song_only_its_source_brings_is_imported_from_it_and_queued_at_the_end(self) -> None:
        # Without a module that downloads songs by the ids of the finder, the found song comes from its source
        await get_module_registry().stop_module(self.loaded_modules[3])
        await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        self.suggest(["w2", "w1"])

        await self.queue_discover(2)
        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1", "w2"])
        self.assertEqual(self.sourcer.hints[0].title, "w2")
        source_song = (await self.find_songs_by_title(["w2"]))[0]
        discover = await self.find_discover()
        self.assertEqual(discover.result, {"song_ids": [library_id, source_song.id]})

    async def test_a_suggest_that_fails_for_good_fails_the_discover_with_its_error(self) -> None:
        await self.save_setting("suggest.max_attempts", 1)
        await self.add_to_queue("Seed")
        self.suggester.failure = "The service broke"

        await self.queue_discover(2)
        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.run_due_works()

        discover = await self.find_discover()
        self.assertEqual(discover.last_error, "The service broke")
        self.assertIsNotNone(discover.ended_at)
        self.assertIsNone(await self.find_ghosts())
        self.assertTrue(await self.queue_discover(2))

    async def test_nothing_to_find_ends_the_discover_with_no_songs(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest([])

        await self.queue_discover(2)
        await self.run_due_works()

        discover = await self.find_discover()
        self.assertEqual(discover.result, {"song_ids": []})
        self.assertEqual(await self.list_children(discover.id, WorkType.FIND_SONG), [])

    async def test_a_radio_deleted_meanwhile_takes_its_discover_and_its_finds_with_it(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)
        finds = await self.list_children(discover.id, WorkType.FIND_SONG)
        async with session_factory() as session:
            await RadioService(session).delete([self.radio_id])

        with self.assertLogs("ov_radio.workers", level="INFO"):
            for find in finds:
                await get_find_worker().run_work(find.id)
            await get_discover_worker().finish_work(discover, {"song_ids": []}, None)

        async with session_factory() as session:
            self.assertEqual(await WorkService(session).find_by_ids([discover.id, finds[0].id]), [])

    # endregion

    # region When a radio discovers

    async def test_a_discover_whose_suggest_is_parked_does_not_count_and_the_radio_discovers_again(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        self.assertTrue(await self.queue_discover(1))
        discover = await self.find_discover()
        await get_discover_worker().run_work(discover.id)
        suggest = (await self.list_children(discover.id, WorkType.SUGGEST))[0]
        self.assertEqual(await self.find_ghosts(), [])

        await get_module_registry().stop_module(self.loaded_modules[0])
        await get_suggest_worker().run_work(suggest.id)

        self.assertEqual((await self.find_work(suggest.id)).run_at, PARKED_RUN_AT)
        self.assertIsNone(await self.find_ghosts())
        await get_module_registry().start_module(self.loaded_modules[0])
        self.assertTrue(await self.queue_discover(1))

    async def test_a_discover_whose_find_waits_for_its_module_does_not_count_and_shows_no_ghost(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)
        self.assertEqual(await self.find_ghosts(), ["w1"])

        await get_module_registry().stop_module(self.loaded_modules[1])
        find = (await self.list_children(discover.id, WorkType.FIND_SONG))[0]
        await get_find_worker().run_work(find.id)

        self.assertEqual((await self.find_work(find.id)).run_at, PARKED_RUN_AT)
        self.assertIsNone(await self.find_ghosts())
        self.assertTrue(await self.queue_discover(1))

    async def test_a_discover_whose_import_waits_for_its_module_does_not_count_and_shows_no_ghost(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)
        await self.run_finds_and_queue_step(discover)
        self.assertEqual(await self.find_ghosts(), ["w1"])

        await get_module_registry().stop_module(self.loaded_modules[3])
        import_work = (await self.list_children(discover.id, WorkType.IMPORT))[0]
        await get_download_worker().run_work(import_work.id)
        song_download = (await self.list_children(import_work.id, WorkType.SONG_DOWNLOAD))[0]
        await get_download_worker().run_work(song_download.id)

        self.assertEqual((await self.find_work(song_download.id)).run_at, PARKED_RUN_AT)
        self.assertIsNone(await self.find_ghosts())
        self.assertTrue(await self.queue_discover(1))

    async def test_a_discover_whose_imports_run_counts_shows_what_it_imports_and_refuses_another(self) -> None:
        await self.add_to_queue("Seed")
        await self.create_library_song("lib")
        self.suggest(["lib", "w1", "w2"])
        discover = await self.run_discover_until_its_finds(3)
        self.assertEqual(await self.find_ghosts(), ["lib", "w1", "w2"])

        await self.run_finds_and_queue_step(discover)

        # The song of the library is in the queue and has no ghost, the new ones wait for their import
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib"])
        self.assertEqual(await self.find_ghosts(), ["w1", "w2"])
        self.assertFalse(await self.queue_discover(1))

        await self.run_due_works()

        self.assertIsNone(await self.find_ghosts())
        self.assertTrue(await self.queue_discover(1))

    async def test_the_finds_that_found_nothing_leave_no_ghost_and_the_others_show_count_at_most(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["a", "b", "c", "d"])
        self.finder.missing.add("a")
        discover = await self.run_discover_until_its_finds(2)
        finds = await self.list_children(discover.id, WorkType.FIND_SONG)
        self.assertEqual(await self.find_ghosts(), ["a", "b"])

        await get_find_worker().run_work(finds[0].id)
        self.assertEqual(await self.find_ghosts(), ["b", "c"])

        await get_find_worker().run_work(finds[1].id)
        self.assertEqual(await self.find_ghosts(), ["b", "c"])

    # endregion

    # region The accounts

    async def test_the_suggest_has_its_own_account_and_the_finds_and_the_imports_have_the_other(self) -> None:
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        suggest_user_id = await self.create_user("suggest user")
        queued = await get_discover_worker().queue_discover(self.radio_id, 1, SUGGESTER_NAME, suggest_user_id,
                                                            self.user_id)
        self.assertTrue(queued)

        await self.run_due_works()

        discover = await self.find_discover()
        self.assertEqual(discover.payload["suggest_account_user_id"], suggest_user_id)
        self.assertEqual(discover.payload["account_user_id"], self.user_id)
        suggest = (await self.list_children(discover.id, WorkType.SUGGEST))[0]
        self.assertEqual(suggest.payload["account_user_id"], suggest_user_id)
        find = (await self.list_children(discover.id, WorkType.FIND_SONG))[0]
        self.assertEqual(find.payload["account_user_id"], self.user_id)
        import_work = (await self.list_children(discover.id, WorkType.IMPORT))[0]
        self.assertEqual(import_work.payload["account_user_id"], self.user_id)

    async def test_the_source_import_of_a_found_song_has_the_account_of_the_finds(self) -> None:
        await get_module_registry().stop_module(self.loaded_modules[3])
        await self.add_to_queue("Seed")
        self.suggest(["w1"])
        self.assertTrue(await self.queue_discover(1))

        await self.run_due_works()

        discover = await self.find_discover()
        import_work = (await self.list_children(discover.id, WorkType.IMPORT))[0]
        self.assertIsNotNone(import_work.payload["source"])
        self.assertEqual(import_work.payload["account_user_id"], self.user_id)

    async def test_a_user_deleted_leaves_no_id_in_the_works_that_used_its_accounts(self) -> None:
        await self.add_to_queue("Seed")
        deleted_id = await self.create_user("deleted")
        kept_id = await self.create_user("kept")
        import_song_id = await self.create_library_song("w1")
        discover_worker = get_discover_worker()
        self.assertTrue(await discover_worker.queue_discover(self.radio_id, 1, SUGGESTER_NAME, deleted_id, deleted_id))
        ended = await self.find_discover()
        await discover_worker.finish_work(ended, {"song_ids": []}, None)
        self.assertTrue(await discover_worker.queue_discover(self.radio_id, 1, SUGGESTER_NAME, kept_id, deleted_id))
        self.assertEqual(await get_download_worker().queue_songs([import_song_id], deleted_id), [import_song_id])

        async with session_factory() as session:
            await UserService(session).delete([deleted_id])

        async with session_factory() as session:
            statement = select(Work).where(Work.type.in_([WorkType.ADD_DISCOVER, WorkType.IMPORT])).order_by(Work.id)
            works = list((await session.scalars(statement)).all())
        self.assertEqual(len(works), 3)
        self.assertIsNotNone(works[0].ended_at)
        self.assertIsNone(works[0].payload["suggest_account_user_id"])
        self.assertIsNone(works[0].payload["account_user_id"])
        self.assertEqual(works[1].payload["suggest_account_user_id"], kept_id)
        self.assertIsNone(works[1].payload["account_user_id"])
        self.assertIsNone(works[2].payload["account_user_id"])

    # endregion

    # region The songs go to the queue when they are there

    async def test_a_song_of_the_library_enters_the_queue_at_once_and_a_new_one_only_after_its_import(self) -> None:
        await self.add_to_queue("Seed")
        await self.create_library_song("lib")
        self.suggest(["new", "lib"])
        discover = await self.run_discover_until_its_finds(2)

        await self.run_finds_and_queue_step(discover)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib"])
        imports = await self.list_children(discover.id, WorkType.IMPORT)
        self.assertEqual(len(imports), 1)
        new_song = (await self.find_songs_by_title(["new"]))[0]
        self.assertEqual(imports[0].payload["song_ids"], [new_song.id])
        self.assertEqual((await self.find_discover()).payload["importing_find_keys"], ["find_0"])

        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib", "new"])

    async def test_a_song_of_the_library_on_its_way_enters_the_queue_at_once_without_an_import(self) -> None:
        await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        await save_song_values(library_id, {"file_status": FileStatus.DOWNLOADING})
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)

        await self.run_finds_and_queue_step(discover)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])
        self.assertEqual(await self.list_children(discover.id, WorkType.IMPORT), [])
        self.assertEqual((await self.find_discover()).result, {"song_ids": [library_id]})
        self.assertIsNone(await self.find_ghosts())

    async def test_a_song_of_the_library_that_needs_a_download_is_imported_and_enters_when_it_is_there(self) -> None:
        await self.add_to_queue("Seed")
        external_ids = [make_external_id(FINDER_PROVIDER, "id", "w1")]
        library_id = await create_song("w1", self.zed_id, external_ids=external_ids)
        await save_song_values(library_id, {"file_status": FileStatus.FAILED})
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)

        await self.run_finds_and_queue_step(discover)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        imports = await self.list_children(discover.id, WorkType.IMPORT)
        self.assertEqual(imports[0].payload["song_ids"], [library_id])
        self.assertEqual(await self.find_ghosts(), ["w1"])

        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])

    async def test_a_new_song_whose_download_fails_does_not_enter_the_queue(self) -> None:
        await self.add_to_queue("Seed")
        await self.create_library_song("lib")
        self.suggest(["lib", "bad", "good"])
        self.downloader.failing_titles.add("bad")

        await self.queue_discover(3)
        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib", "good"])
        bad_song = (await self.find_songs_by_title(["bad"]))[0]
        self.assertEqual(bad_song.file_status, FileStatus.FAILED)
        discover = await self.find_discover()
        self.assertEqual(len(discover.result["song_ids"]), 2)
        self.assertIsNone(await self.find_ghosts())

    async def test_the_songs_enter_in_the_order_of_the_suggestions_the_ones_here_first(self) -> None:
        await self.add_to_queue("Seed")
        await self.create_library_song("lib1")
        await self.create_library_song("lib2")
        self.suggest(["new1", "lib1", "new2", "lib2"])

        await self.queue_discover(4)
        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib1", "lib2", "new1", "new2"])

    async def test_the_songs_of_an_import_that_go_over_the_count_with_the_ones_queued_already_stay_out(self) -> None:
        await get_module_registry().stop_module(self.loaded_modules[2])
        await get_module_registry().start_module(self.add_module("twosongs", TwoSongsSourceModule()))
        await get_module_registry().stop_module(self.loaded_modules[3])
        await self.add_to_queue("Seed")
        await self.create_library_song("lib")
        self.suggest(["lib", "w1"])

        await self.queue_discover(2)
        await self.run_due_works()

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["lib", "w1"])
        discover = await self.find_discover()
        self.assertEqual(len(discover.result["song_ids"]), 2)

    # endregion

    # region Songs that repeat

    async def test_two_suggestions_that_are_the_same_song_make_one_new_song(self) -> None:
        await self.add_to_queue("Seed")
        self.suggester.answers["Seed"] = [build_wanted("w1", "Zed"), build_wanted("w1", "Ann")]

        await self.queue_discover(2)
        await self.run_due_works()

        songs = await self.find_songs_by_title(["w1"])
        self.assertEqual(len(songs), 1)
        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])
        discover = await self.find_discover()
        self.assertEqual(discover.result, {"song_ids": [songs[0].id]})
        self.assertIsNone(discover.last_error)

    async def test_a_song_to_import_that_an_open_work_has_is_on_its_way_and_enters_the_queue_at_once(self) -> None:
        await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        await save_song_values(library_id, {"file_status": FileStatus.REQUESTED})
        self.assertEqual(await get_download_worker().queue_songs([library_id], None), [library_id])
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)

        await self.run_finds_and_queue_step(discover)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), ["w1"])
        self.assertEqual(await self.list_children(discover.id, WorkType.IMPORT), [])

    async def test_a_song_asked_for_that_no_open_work_has_is_imported(self) -> None:
        await self.add_to_queue("Seed")
        library_id = await self.create_library_song("w1")
        await save_song_values(library_id, {"file_status": FileStatus.REQUESTED})
        self.suggest(["w1"])
        discover = await self.run_discover_until_its_finds(1)

        await self.run_finds_and_queue_step(discover)

        self.assertEqual(await self.list_queue(RadioSongOrigin.DISCOVERED), [])
        imports = await self.list_children(discover.id, WorkType.IMPORT)
        self.assertEqual(imports[0].payload["song_ids"], [library_id])

    # endregion
