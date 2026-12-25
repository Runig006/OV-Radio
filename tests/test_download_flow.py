import ov_radio.testing.test_environment  # noqa: F401

import unittest
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.ingest.download_controller import DownloadController
from ov_radio.controllers.http.library.playlist_controller import PlaylistController
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, make_external_id
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

FAKE_NAME = "fakelist"
FAKE_TYPE = "fakelist.test"


class FakeListingModule(Module):
    # A source of its type lists the keys of its ref: each one is a song with that external id, downloaded the first
    # time it is seen
    SOURCE_TYPES = (FAKE_TYPE,)

    def __init__(self) -> None:
        self.downloaded: set[str] = set()
        self.failure: str | None = None

    def check_ref(self, source_type: str, ref: dict[str, Any]) -> None:
        if "keys" not in ref:
            raise InvalidRefError("The ref has no keys")

    async def download_source(self, source: dict[str, Any], origin: int, call: ModuleContext,
                              hint: Any) -> bool | AsyncIterator[tuple[Song, bool]]:
        if source["type"] not in self.SOURCE_TYPES:
            return False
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
        async with session_factory() as session:
            work = await WorkService(session).find_source_work(playlist_id, source["id"])
            if work is None:
                await PlaylistController().queue_playlist_sync(playlist_id=playlist_id, source_id=source["id"],
                                                               session=session, user=self.build_caller())
                work = await WorkService(session).find_source_work(playlist_id, source["id"])
        await get_download_worker().run_work(work.id)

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

    async def find_meta_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 50)

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            return await session.get(Work, work_id)

    async def save_download_work(self, source_type: str, ref: dict[str, Any]) -> int:
        item = {
            "type": WorkType.DOWNLOAD,
            "payload": {"type": source_type, "ref": ref},
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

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

        # The songs downloaded now wait for meta in one work, with every module
        meta_works = await self.find_meta_works()
        self.assertEqual(len(meta_works), 1)
        self.assertEqual(len(meta_works[0].payload["song_ids"]), 3)
        self.assertEqual(meta_works[0].payload["modules"], [])

    async def test_a_second_sync_that_downloads_nothing_new_makes_no_meta_work(self) -> None:
        source = make_source(["a", "b"], False)
        playlist_id = await self.save_playlist([source], [])
        await self.sync_source(playlist_id, source)
        await self.sync_source(playlist_id, source)

        self.assertEqual(len(await self.find_meta_works()), 1)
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

    async def test_a_failure_is_written_on_the_source_and_the_work_tries_again(self) -> None:
        source = make_source(["a"], False)
        playlist_id = await self.save_playlist([source], [])
        self.module.failure = "The site is down"

        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await self.sync_source(playlist_id, source)

        stored = await self.read_source(playlist_id, source["id"])
        self.assertEqual(stored["last_error"], "The site is down")
        self.assertIsNotNone(stored["attempted_at"])
        self.assertIsNone(stored["synced_at"])
        async with session_factory() as session:
            work = await WorkService(session).find_source_work(playlist_id, source["id"])
        self.assertEqual(work.attempts, 1)
        self.assertEqual(await self.list_entries(playlist_id), [])

    async def test_a_new_source_with_a_ref_its_module_refuses_is_not_saved(self) -> None:
        source = make_source(["a"], False)
        source["ref"] = {}
        with self.assertRaisesRegex(InvalidRefError, "Source 1: The ref has no keys"):
            await self.save_playlist([source], [])

    # endregion

    # region Single downloads

    async def test_a_single_download_puts_nothing_in_a_playlist(self) -> None:
        source = make_source(["x"], False)
        playlist_id = await self.save_playlist([source], [])
        work_id = await self.save_download_work(FAKE_TYPE, {"keys": ["a", "b"]})

        await get_download_worker().run_work(work_id)

        self.assertIsNone(await self.find_work(work_id))
        self.assertEqual(await self.list_entries(playlist_id), [])
        meta_works = await self.find_meta_works()
        self.assertEqual(len(meta_works), 1)
        self.assertEqual(len(meta_works[0].payload["song_ids"]), 2)

    async def test_a_type_no_module_downloads_fails_the_work(self) -> None:
        work_id = await self.save_download_work("nobody.test", {})
        with self.assertLogs("ov_radio.workers", level="ERROR"):
            await get_download_worker().run_work(work_id)
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 1)
        self.assertEqual(work.last_error, "No module downloads sources of type nobody.test")

    async def test_the_same_download_is_queued_once_and_a_bad_ref_never(self) -> None:
        controller = DownloadController()
        caller = self.build_caller()
        async with session_factory() as session:
            first = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None, session=session, user=caller)
            second = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["a"]}, hint=None, session=session, user=caller)
            other = await controller.queue_download(type=FAKE_TYPE, ref={"keys": ["b"]}, hint=None, session=session, user=caller)
            with self.assertRaisesRegex(InvalidRefError, "The ref has no keys"):
                await controller.queue_download(type=FAKE_TYPE, ref={}, hint=None, session=session, user=caller)
            with self.assertRaisesRegex(InvalidRefError, "No module downloads sources of type nobody.test"):
                await controller.queue_download(type="nobody.test", ref={}, hint=None, session=session, user=caller)
        self.assertEqual(first, {"queued": True})
        self.assertEqual(second, {"queued": False})
        self.assertEqual(other, {"queued": True})

    # endregion


if __name__ == "__main__":
    unittest.main()
