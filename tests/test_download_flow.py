import ov_radio.testing.test_environment  # noqa: F401

import asyncio
import unittest
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.ingest.download_controller import DownloadController
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.database.base import utc_now
from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, make_external_id, make_source_form
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker

FAKE_NAME = "fakelist"
FAKE_TYPE = "fakelist.test"
FAKE_META_NAME = "fakemeta"
# Longest wait of a test: a failure shows as a timeout, never as a hang
TIMEOUT_SECONDS = 5


class FakeListingModule(Module):
    # A source of its type lists the keys of its ref: each one is a song with that external id, downloaded the first
    # time it is seen
    def __init__(self) -> None:
        self.downloaded: set[str] = set()
        self.failure: str | None = None

    def list_resources_forms(self) -> list[dict[str, Any]]:
        return [make_source_form(FAKE_TYPE)]

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        if "keys" not in ref:
            raise InvalidRefError("The ref has no keys")

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> Literal[False] | AsyncIterator[tuple[Song, bool]]:
        if self.failure is not None:
            raise RuntimeError(self.failure)
        return self.iterate_songs(source, origin, call.session)

    async def iterate_songs(self, source: dict[str, Any], origin: int,
                            session: AsyncSession) -> AsyncIterator[tuple[Song, bool]]:
        for key in source["ref"]["keys"]:
            # A known song by its external id, as a real module looks for it; else a new one
            song_service = SongService(session)
            songs = await song_service.find_songs_by_external_ids(FAKE_TYPE, "id", [key])
            if not songs:
                item = {
                    "title": "Song " + key,
                    "origin": origin,
                    "file_status": FileStatus.PENDING,
                    "info_status": InfoStatus.PENDING,
                    "external_ids": [make_external_id(FAKE_TYPE, "id", key)],
                }
                songs = await song_service.save([item])
            is_downloaded = key not in self.downloaded
            self.downloaded.add(key)
            yield songs[0], is_downloaded


class FakeMetaModule(Module):
    # Meta that merges the songs of some titles into other songs and sends the ones of others to the trash telling
    # nobody, as a meta cut short or the user by hand would; the songs of the failed titles fail. Once started it waits
    # for its gate, open unless a test closes it
    def __init__(self) -> None:
        self.kept_id_by_title: dict[str, int] = {}
        self.trashed_titles: list[str] = []
        self.failed_titles: list[str] = []
        self.started = asyncio.Event()
        self.gate = asyncio.Event()
        self.gate.set()

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        song_service = SongService(context.session)
        failed = {}
        for song in await song_service.find_by_ids(song_ids):
            if song.title in self.kept_id_by_title:
                await song_service.merge(self.kept_id_by_title[song.title], [song.id])
            elif song.title in self.trashed_titles:
                await song_service.delete([song.id], trash=True)
            elif song.title in self.failed_titles:
                failed[song.id] = "Meta is down"
        self.started.set()
        await asyncio.wait_for(self.gate.wait(), TIMEOUT_SECONDS)
        return ProcessedSongs(failed=failed, merged={})


def make_source(keys: list[str], sync_deletes: bool) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "type": FAKE_TYPE,
        "ref": {"keys": keys},
        "options": {},
        "sync_deletes": sync_deletes,
        "sync_interval_hours": None,
    }


class TestDownloadFlow(DatabaseTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.module = FakeListingModule()
        loaded = self.add_module(FAKE_NAME, self.module)
        await get_module_registry().start_module(loaded)
        await self.register_settings()
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            self.user_id = user.id

    # region Helpers

    def build_caller(self) -> User:
        # The owner as the controller gets it from the session: one that makes playlists and brings songs
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value, Permission.PLAYLISTS_CREATE.value]
        return User(id=self.user_id, name="owner", password="test", permissions=permissions)

    async def save_playlist(self, sources: list[dict[str, Any]], songs: list[dict[str, Any]]) -> int:
        item = {
            "users": [{"user_id": self.user_id, "can_edit": True}],
            "name": "Playlist",
            "public": False,
            "sources": sources,
            "songs": songs,
        }
        async with session_factory() as session:
            saved = await PlaylistController().save_models(items=[item], session=session, user=self.build_caller())
        return saved[0]["id"]

    async def sync_source(self, playlist_id: int, source: dict[str, Any]) -> None:
        # The sync asked for now, and every work it waits for, run to the end
        await self.queue_sync(playlist_id, source)
        await self.run_due_works()

    async def queue_sync(self, playlist_id: int, source: dict[str, Any]) -> None:
        async with session_factory() as session:
            await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=source["id"],
                                                           session=session, user=self.build_caller())

    async def start_meta_module(self) -> FakeMetaModule:
        # The meta of the songs of the imports from now on
        meta = FakeMetaModule()
        await get_module_registry().start_module(self.add_module(FAKE_META_NAME, meta))
        return meta

    async def change_keys(self, playlist_id: int, source: dict[str, Any], keys: list[str]) -> None:
        playlist = await self.find_playlist(playlist_id)
        sources = []
        for stored in playlist.sources:
            changed = dict(stored)
            if changed["id"] == source["id"]:
                changed["ref"] = {"keys": keys}
            sources.append(changed)
        async with session_factory() as session:
            await PlaylistService(session).save([{"id": playlist_id, "sources": sources}])

    async def find_playlist(self, playlist_id: int) -> Any:
        async with session_factory() as session:
            playlists = await PlaylistService(session).find_by_ids([playlist_id])
        return playlists[0]

    async def list_entries(self, playlist_id: int) -> list[tuple[str, str | None]]:
        # Each entry as the title of its song and its source
        playlist = await self.find_playlist(playlist_id)
        song_ids = []
        for playlist_song in playlist.playlist_songs:
            song_ids.append(playlist_song.song_id)
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids(song_ids)
        title_by_id = {}
        for song in songs:
            title_by_id[song.id] = song.title
        entries = []
        for playlist_song in playlist.playlist_songs:
            entries.append((title_by_id[playlist_song.song_id], playlist_song.source_id))
        return entries

    async def read_source(self, playlist_id: int, source_id: str) -> dict[str, Any]:
        playlist = await self.find_playlist(playlist_id)
        for source in playlist.sources:
            if source["id"] == source_id:
                return source
        raise LookupError(source_id)

    async def find_works(self, work_type: WorkType) -> list[Work]:
        # Every work of the type, open or ended, in the order they were made
        async with session_factory() as session:
            statement = select(Work).where(Work.type == work_type).order_by(Work.id)
            return list(await session.scalars(statement))

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            works = await WorkService(session).find_by_ids([work_id])
        if not works:
            return None
        return works[0]

    async def queue_single_download(self, source_type: str, ref: dict[str, Any]) -> None:
        source = {
            "type": source_type,
            "ref": ref,
            "options": {},
        }
        await get_download_worker().queue_source(source, None, self.user_id)

    # endregion

    # region Sources of a playlist

    async def test_a_sync_puts_the_songs_of_the_source_in_its_order_and_once(self) -> None:
        source = make_source(["a", "b", "a", "c"], False)
        playlist_id = await self.save_playlist([source], [])

        await self.sync_source(playlist_id, source)

        self.assertEqual(await self.list_entries(playlist_id), [
            ("Song a", source["id"]),
            ("Song b", source["id"]),
            ("Song c", source["id"]),
        ])
        stored = await self.read_source(playlist_id, source["id"])
        self.assertIsNotNone(stored["synced_at"])
        self.assertEqual(stored["synced_at"], stored["attempted_at"])
        self.assertIsNone(stored["last_error"])

        # The songs downloaded went through meta in one work of the import, with every module, and the sync ended with
        # them
        meta_works = await self.find_works(WorkType.META)
        self.assertEqual(len(meta_works), 1)
        self.assertEqual(len(meta_works[0].payload["song_ids"]), 3)
        self.assertEqual(meta_works[0].payload["modules"], [])
        sync = (await self.find_works(WorkType.SYNC_SOURCE))[0]
        sync = await self.find_work(sync.id)
        self.assertEqual(len(sync.result["song_ids"]), 3)
        self.assertIsNone(sync.last_error)
        self.assertIsNotNone(sync.ended_at)
        self.assertIsNone(sync.run_at)

    async def test_a_second_sync_that_downloads_nothing_new_makes_no_meta_work(self) -> None:
        source = make_source(["a", "b"], False)
        playlist_id = await self.save_playlist([source], [])
        await self.sync_source(playlist_id, source)
        await self.sync_source(playlist_id, source)

        self.assertEqual(len(await self.find_works(WorkType.META)), 1)
        self.assertEqual(len(await self.list_entries(playlist_id)), 2)

    async def test_entries_by_hand_keep_their_place_around_the_block_of_the_source(self) -> None:
        first_id = await create_song("By hand first")
        last_id = await create_song("By hand last")
        source = make_source(["a"], False)
        playlist_id = await self.save_playlist([source], [
            {"song_id": first_id, "source_id": None},
            {"song_id": last_id, "source_id": None},
        ])
        await self.sync_source(playlist_id, source)
        self.assertEqual(await self.list_entries(playlist_id), [
            ("By hand first", None),
            ("By hand last", None),
            ("Song a", source["id"]),
        ])

        # The block of the source stays where its first entry was
        playlist = await self.find_playlist(playlist_id)
        songs = []
        for playlist_song in playlist.playlist_songs:
            songs.append({"song_id": playlist_song.song_id, "source_id": playlist_song.source_id})
        moved = [songs[0], songs[2], songs[1]]
        async with session_factory() as session:
            await PlaylistService(session).save([{"id": playlist_id, "songs": moved}])
        await self.change_keys(playlist_id, source, ["b", "a"])
        await self.sync_source(playlist_id, source)

        self.assertEqual(await self.list_entries(playlist_id), [
            ("By hand first", None),
            ("Song b", source["id"]),
            ("Song a", source["id"]),
            ("By hand last", None),
        ])

    async def test_without_sync_deletes_a_song_that_left_the_source_stays_after_the_new_ones(self) -> None:
        source = make_source(["a", "b"], False)
        playlist_id = await self.save_playlist([source], [])
        await self.sync_source(playlist_id, source)
        await self.change_keys(playlist_id, source, ["c", "a"])
        await self.sync_source(playlist_id, source)

        titles = []
        for title, source_id in await self.list_entries(playlist_id):
            titles.append(title)
        self.assertEqual(titles, ["Song c", "Song a", "Song b"])

    async def test_with_sync_deletes_a_song_that_left_the_source_goes(self) -> None:
        source = make_source(["a", "b"], True)
        playlist_id = await self.save_playlist([source], [])
        await self.sync_source(playlist_id, source)
        await self.change_keys(playlist_id, source, ["c", "a"])
        await self.sync_source(playlist_id, source)

        titles = []
        for title, source_id in await self.list_entries(playlist_id):
            titles.append(title)
        self.assertEqual(titles, ["Song c", "Song a"])

    async def test_a_failure_tries_the_download_again_and_the_sync_waits_for_it(self) -> None:
        source = make_source(["a"], False)
        playlist_id = await self.save_playlist([source], [])
        self.module.failure = "The site is down"

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.sync_source(playlist_id, source)

        # The download keeps its attempt for later and its parents wait for it; the source is as it was
        download = (await self.find_works(WorkType.DOWNLOAD))[0]
        self.assertEqual(download.attempts, 1)
        self.assertEqual(download.last_error, "The site is down")
        self.assertGreater(download.run_at, utc_now())
        self.assertIsNone((await self.find_works(WorkType.SYNC_SOURCE))[0].run_at)
        self.assertIsNone((await self.read_source(playlist_id, source["id"]))["attempted_at"])

    async def test_a_download_that_fails_for_good_ends_the_sync_with_its_error_on_the_source(self) -> None:
        await self.save_setting("downloads.max_attempts", 1)
        source = make_source(["a"], False)
        playlist_id = await self.save_playlist([source], [])
        self.module.failure = "The site is down"

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.sync_source(playlist_id, source)

        stored = await self.read_source(playlist_id, source["id"])
        self.assertEqual(stored["last_error"], "The site is down")
        self.assertIsNotNone(stored["attempted_at"])
        self.assertIsNone(stored["synced_at"])
        self.assertEqual(await self.list_entries(playlist_id), [])

        # Every work of the chain ended with the error and stays, for the log
        for work_type in (WorkType.DOWNLOAD, WorkType.IMPORT, WorkType.SYNC_SOURCE):
            work = await self.find_work((await self.find_works(work_type))[0].id)
            self.assertEqual(work.last_error, "The site is down")
            self.assertIsNotNone(work.ended_at)
            self.assertIsNone(work.run_at)

    async def test_a_new_source_with_a_ref_its_module_refuses_is_not_saved(self) -> None:
        source = make_source(["a"], False)
        source["ref"] = {}
        with self.assertRaisesRegex(InvalidRefError, "Source 1: The ref has no keys"):
            await self.save_playlist([source], [])

    # endregion

    # region Meta of the songs of a source

    async def test_a_song_merged_or_trashed_after_its_download_is_written_as_it_is_now(self) -> None:
        # Meta merges one song and the trash takes another without telling the sync, as the user by hand would
        kept_id = await create_song("Kept")
        meta = await self.start_meta_module()
        meta.kept_id_by_title["Song a"] = kept_id
        meta.trashed_titles.append("Song b")
        source = make_source(["a", "b", "c"], False)
        playlist_id = await self.save_playlist([source], [])

        await self.sync_source(playlist_id, source)

        self.assertEqual(await self.list_entries(playlist_id), [
            ("Kept", source["id"]),
            ("Song c", source["id"]),
        ])
        sync = await self.find_work((await self.find_works(WorkType.SYNC_SOURCE))[0].id)
        self.assertIsNone(sync.last_error)
        self.assertEqual(len(sync.result["song_ids"]), 2)

    async def test_a_meta_paused_after_a_merge_runs_again_and_the_sync_writes_the_song_that_stays(self) -> None:
        kept_id = await create_song("Kept")
        meta = await self.start_meta_module()
        meta.kept_id_by_title["Song a"] = kept_id
        meta.gate.clear()
        source = make_source(["a", "b"], False)
        playlist_id = await self.save_playlist([source], [])
        await self.queue_sync(playlist_id, source)
        await self.run_due_works([WorkType.SYNC_SOURCE, WorkType.IMPORT, WorkType.DOWNLOAD])

        # The meta of the import merged and is cut short, as a pause cuts it: its row stays, and it runs again whole
        meta_id = (await self.find_works(WorkType.META))[0].id
        task = asyncio.create_task(get_meta_worker().run_work(meta_id))
        await asyncio.wait_for(meta.started.wait(), TIMEOUT_SECONDS)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        cut_meta = await self.find_work(meta_id)
        self.assertIsNone(cut_meta.ended_at)
        self.assertIsNotNone(cut_meta.run_at)
        meta.gate.set()

        await self.run_due_works()

        self.assertEqual(await self.list_entries(playlist_id), [
            ("Kept", source["id"]),
            ("Song b", source["id"]),
        ])
        self.assertIsNotNone((await self.find_work(meta_id)).ended_at)

    async def test_a_song_that_fails_in_meta_does_not_hold_the_sync_and_comes_back_on_its_own(self) -> None:
        meta = await self.start_meta_module()
        meta.failed_titles.append("Song a")
        source = make_source(["a", "b"], False)
        playlist_id = await self.save_playlist([source], [])

        await self.sync_source(playlist_id, source)

        self.assertEqual(len(await self.list_entries(playlist_id)), 2)
        sync = await self.find_work((await self.find_works(WorkType.SYNC_SOURCE))[0].id)
        self.assertIsNotNone(sync.ended_at)
        self.assertIsNone(sync.last_error)
        meta_works = await self.find_works(WorkType.META)
        self.assertEqual(len(meta_works), 2)
        retry = meta_works[1]
        self.assertIsNone(retry.parent_id)
        self.assertIsNone(retry.ended_at)
        self.assertEqual(retry.attempts, 1)
        self.assertEqual(retry.last_error, "Meta is down")
        self.assertEqual(retry.payload["modules"], [FAKE_META_NAME])
        self.assertEqual(len(retry.payload["song_ids"]), 1)

    async def test_a_source_keeps_the_module_whose_form_wrote_it_and_the_download_does_not_get_it(self) -> None:
        source = make_source(["a"], False)
        source["module"] = "another"
        playlist_id = await self.save_playlist([source], [])

        await self.sync_source(playlist_id, source)

        self.assertEqual(await self.list_entries(playlist_id), [("Song a", source["id"])])
        self.assertEqual((await self.read_source(playlist_id, source["id"]))["module"], "another")
        download = (await self.find_works(WorkType.DOWNLOAD))[0]
        self.assertEqual(set(download.payload["source"]), {"type", "ref", "options"})

    # endregion

    # region Single downloads

    async def test_a_single_download_puts_nothing_in_a_playlist(self) -> None:
        source = make_source(["x"], False)
        playlist_id = await self.save_playlist([source], [])
        await self.run_due_works()
        await self.queue_single_download(FAKE_TYPE, {"keys": ["a", "b"]})

        await self.run_due_works()

        self.assertEqual(await self.list_entries(playlist_id), [("Song x", source["id"])])
        imports = await self.find_works(WorkType.IMPORT)
        imported = ImportResult.from_payload((await self.find_work(imports[1].id)).result)
        self.assertEqual(len(imported.downloaded_ids), 2)
        self.assertEqual([song.song_id for song in imported.songs], imported.downloaded_ids)
        first_external_id = {
            "provider": FAKE_TYPE,
            "key_type": "id",
            "external_id": "a",
        }
        self.assertEqual(imported.songs[0].external_id, first_external_id)
        meta_works = await self.find_works(WorkType.META)
        self.assertEqual(len(meta_works), 2)
        self.assertEqual(len(meta_works[1].payload["song_ids"]), 2)

    async def test_a_type_no_module_downloads_fails_the_work(self) -> None:
        await self.queue_single_download("nobody.test", {})
        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.run_due_works()
        work = (await self.find_works(WorkType.DOWNLOAD))[0]
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "No module downloads sources of type nobody.test")

    async def test_the_same_download_is_queued_once_and_a_bad_ref_never(self) -> None:
        controller = DownloadController()
        caller = self.build_caller()
        first = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None, user=caller)
        second = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None, user=caller)
        other = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["b"]}, hint=None, user=caller)
        with self.assertRaisesRegex(InvalidRefError, "The ref has no keys"):
            await controller.queue_download(type=FAKE_TYPE, ref={}, hint=None, user=caller)
        with self.assertRaisesRegex(InvalidRefError, "No module downloads sources of type nobody.test"):
            await controller.queue_download(type="nobody.test", ref={}, hint=None, user=caller)
        self.assertEqual(first, {"queued": True})
        self.assertEqual(second, {"queued": False})
        self.assertEqual(other, {"queued": True})

    # endregion


if __name__ == "__main__":
    unittest.main()
