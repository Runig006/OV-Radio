import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import User
from ov_radio.models.work import PARKED_RUN_AT, Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.find_result import FindResult
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import (
    create_artist,
    create_song,
    make_external_id,
    make_source_form,
    save_song_values,
)
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.find_worker import get_find_worker
from tests.test_suggest_flow import FINDER_NAME, FINDER_PROVIDER

FLOW_LOGGER = "ov_radio.modules.pipelines.find_flow"
SOURCE_NAME = "fakesourcer"
SOURCE_TYPE = "fakefind.test"


def build_found_hint(hint: SongHint) -> SongHint:
    # What the finder believes the found song is: the wanted one, with the id of its service
    external_id = SongExternalId(provider=FINDER_PROVIDER, key_type="id", external_id=hint.title, source=FINDER_NAME)
    return SongHint(
        title=hint.title,
        artists=list(hint.artists),
        duration=hint.duration,
        external_ids=[external_id],
    )


class FindingModule(Module):
    # Finds a wanted song by its title, from a source of its title. It does not find the titles of missing, fails for the
    # ones of failing, and on_find runs before it looks
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.missing: set[str] = set()
        self.failing: set[str] = set()
        self.on_find: Callable[[SongHint], Awaitable[None]] | None = None

    async def find_song_sources(self, hints: list[SongHint], context: ModuleContext) -> list[FoundSource]:
        found_sources = []
        for hint in hints:
            self.asked.append(hint.title)
            if self.on_find is not None:
                await self.on_find(hint)
            if hint.title in self.failing:
                raise RuntimeError("The finder broke")
            if hint.title in self.missing:
                continue
            source = {
                "type": SOURCE_TYPE,
                "ref": {
                    "key": hint.title,
                },
            }
            found_sources.append(FoundSource(hint, build_found_hint(hint), source))
        return found_sources


class SourceModule(Module):
    # Downloads the source of one song: the song of its key, saved new and named by the hint when the library has none
    def __init__(self) -> None:
        self.hints: list[SongHint | None] = []

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(SOURCE_TYPE)]

    async def download_source(self, source: dict[str, Any], origin: int, context: ModuleContext,
                              hint: SongHint | None) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        self.hints.append(hint)
        return self.iterate_song(source["ref"]["key"], origin, hint, context.session)

    async def iterate_song(self, key: str, origin: int, hint: SongHint | None,
                           session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        song_service = SongService(session)
        songs = await song_service.find_songs_by_external_ids(FINDER_PROVIDER, "id", [key])
        if songs:
            if songs[0].deleted_at is None:
                yield songs[0], False
            return
        item = {
            "title": hint.title,
            "origin": origin,
            "file_status": FileStatus.PLACED,
            "info_status": InfoStatus.PENDING,
            "duration": hint.duration,
            "info_hint": hint.to_info_hint(),
            "external_ids": [make_external_id(FINDER_PROVIDER, "id", key)],
        }
        saved = await song_service.save([item])
        yield saved[0], True


class TestFindFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.finder = FindingModule()
        self.sourcer = SourceModule()
        self.loaded_modules = [
            self.add_module(FINDER_NAME, self.finder),
            self.add_module(SOURCE_NAME, self.sourcer),
        ]
        for loaded in self.loaded_modules:
            await get_module_registry().start_module(loaded)
        await self.register_settings()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id
        self.zed_id = await create_artist("Zed")

    # region Helpers

    def build_wanted(self, title: str) -> SongHint:
        return SongHint(
            title=title,
            artists=["Zed"],
            duration=200,
        )

    async def create_found_song(self, title: str, key: str) -> int:
        # A song of the library that has the id of the finder for that key
        song_id = await create_song(title, None, None, None, [make_external_id(FINDER_PROVIDER, "id", key)])
        await save_song_values(song_id, {"file_status": FileStatus.PLACED})
        return song_id

    async def run_find(self, wanted: SongHint) -> Work:
        # A find as a discover makes it, run by its worker, read back with its result
        item = {
            "type": WorkType.FIND_SONG,
            "payload": {
                "wanted": wanted.to_payload(),
                "account_user_id": self.user_id,
            },
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        await get_find_worker().run_work(works[0].id)
        async with session_factory() as session:
            return (await WorkService(session).find_by_ids([works[0].id]))[0]

    def read_found(self, work: Work) -> FindResult:
        self.assertIsNone(work.last_error)
        return FindResult.from_payload(work.result)

    # endregion

    # region Library

    async def test_a_song_of_the_library_is_found_without_asking_the_finders(self) -> None:
        song_id = await create_song("w1", self.zed_id)
        await save_song_values(song_id, {"duration": 200})

        found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertEqual(found.song_id, song_id)
        self.assertIsNone(found.found)
        self.assertEqual(self.finder.asked, [])

    async def test_a_suggested_song_of_the_library_is_found_by_its_file_whatever_its_ids_and_artists(self) -> None:
        # A song of the library with no external id, artist nor duration: the suggestion of it only proves it by its file
        song_id = await create_song("Uploaded", None)
        await save_song_values(song_id, {"file_status": FileStatus.PLACED, "md5": "0123456789abcdef0123456789abcdef"})
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            wanted = SongHint.from_song(songs[0])

        found = self.read_found(await self.run_find(wanted))

        self.assertEqual(found.song_id, song_id)
        self.assertEqual(self.finder.asked, [])

    # endregion

    # region Finders

    async def test_a_found_song_comes_with_its_source_and_what_its_finder_believes_it_is(self) -> None:
        found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertIsNone(found.song_id)
        source = {
            "type": SOURCE_TYPE,
            "ref": {
                "key": "w1",
            },
        }
        self.assertEqual(found.found.source, source)
        self.assertEqual(found.found.wanted.title, "w1")
        self.assertEqual(found.found.hint.external_ids[0].provider, FINDER_PROVIDER)
        self.assertEqual(found.found.hint.external_ids[0].external_id, "w1")
        self.assertEqual(self.finder.asked, ["w1"])

    async def test_a_found_song_the_library_has_is_that_song(self) -> None:
        known_id = await self.create_found_song("Known as other", "w1")

        found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertEqual(found.song_id, known_id)
        self.assertIsNone(found.found)

    async def test_a_song_in_the_trash_is_not_brought_back(self) -> None:
        trashed_id = await self.create_found_song("w1", "w1")
        await save_song_values(trashed_id, {"deleted_at": utc_now()})

        found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertIsNone(found.song_id)
        self.assertIsNone(found.found)

    async def test_a_found_song_whose_download_failed_is_given_back_to_download_it_again(self) -> None:
        failed_id = await self.create_found_song("w1", "w1")
        await save_song_values(failed_id, {"file_status": FileStatus.FAILED})

        found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertEqual(found.song_id, failed_id)

    async def test_a_found_song_whose_file_is_missing_is_left_out(self) -> None:
        missing_id = await self.create_found_song("w1", "w1")
        await save_song_values(missing_id, {"file_status": FileStatus.MISSING})

        with self.assertLogs(FLOW_LOGGER, level="INFO") as logs:
            found = self.read_found(await self.run_find(self.build_wanted("w1")))

        self.assertIn("Find: w1 has no file", logs.output[-1])
        self.assertIsNone(found.song_id)
        self.assertIsNone(found.found)

    async def test_a_song_not_found_ends_the_work_without_an_error(self) -> None:
        self.finder.missing.add("w1")

        work = await self.run_find(self.build_wanted("w1"))

        found = self.read_found(work)
        self.assertIsNone(found.song_id)
        self.assertIsNone(found.found)
        self.assertIsNone(work.run_at)
        self.assertEqual(work.attempts, 0)

    async def test_a_finder_that_fails_fails_the_work_for_a_retry(self) -> None:
        self.finder.failing.add("w1")

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.run_find(self.build_wanted("w1"))

        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "The finder broke")
        self.assertIsNone(work.ended_at)
        self.assertGreater(work.run_at, utc_now())

    async def test_a_find_that_fails_every_attempt_ends_with_its_error_and_stays(self) -> None:
        await self.save_setting("find.max_attempts", 1)
        self.finder.failing.add("w1")

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work = await self.run_find(self.build_wanted("w1"))

        self.assertEqual(work.last_error, "The finder broke")
        self.assertIsNone(work.result)
        self.assertIsNotNone(work.ended_at)
        self.assertIsNone(work.run_at)

    async def test_without_a_finder_module_the_work_waits_for_one(self) -> None:
        await get_module_registry().stop_module(self.loaded_modules[0])

        work = await self.run_find(self.build_wanted("w1"))

        self.assertEqual(work.run_at, PARKED_RUN_AT)
        self.assertIsNone(work.ended_at)

    # endregion
