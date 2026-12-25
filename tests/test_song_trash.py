import ov_radio.testing.test_environment  # noqa: F401

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from unittest.mock import patch

from sqlalchemy import func, select

from ov_radio.database import session_factory
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import (
    create_album,
    create_artist,
    create_song,
    find_song,
    make_external_id,
    save_song_values,
)
from ov_radio.testing.http_test_case import HttpTestCase
from ov_radio.workers.system.change_queue import ChangeQueue

DOWNLOAD_NAME = "faketrashdownload"
FAKE_KEY = "faketrash.test"
OTHER_KEY = "othertrash.test"
FILE_REF = "local://Artist/Song.opus"
TRASHED_AT = datetime(2026, 1, 1)


class FakeDownloadModule(Module):
    # Downloads songs from their key
    EXTERNAL_KEYS = {
        FAKE_KEY: {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://fake.test/{id}",
                },
            },
        },
    }

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        values = {
            "id": external_id,
        }
        return values

    async def download_songs(self, song_ids: list[int], context: ModuleContext) -> AsyncIterator[tuple[Song, bool]]:
        # It downloads none of the songs it is offered: they stay untaken
        downloaded: list[tuple[Song, bool]] = []
        for song, is_downloaded in downloaded:
            yield song, is_downloaded


class TestSongTrash(HttpTestCase):
    # Sending songs to the trash, deleting them for good, listing the trash and restoring from it

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        keys = {FAKE_KEY: ExternalKey(FAKE_KEY, FakeDownloadModule.EXTERNAL_KEYS[FAKE_KEY])}
        patcher = patch.dict(get_module_registry().external_keys_by_name, keys)
        patcher.start()
        self.addCleanup(patcher.stop)
        loaded = self.add_module(DOWNLOAD_NAME, FakeDownloadModule())
        await get_module_registry().start_module(loaded)
        await self.register_settings()
        self.queue = ChangeQueue()
        queue_patcher = patch("ov_radio.workers.system.change_tracker.get_change_queue", return_value=self.queue)
        queue_patcher.start()
        self.addCleanup(queue_patcher.stop)
        self.editor_id = await self.log_in_with("editor", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])

    # region Helpers

    async def create_full_song(self, title: str, video_id: str) -> int:
        # A song with a file, an external id, an artist, an album, a genre and a place in a playlist
        artist_id = await create_artist(f"Artist of {title}")
        album_id = await create_album(f"Album of {title}", artist_id, [])
        external_ids = [make_external_id(FAKE_KEY, "id", video_id)]
        song_id = await create_song(title, artist_id, album_id, None, external_ids)
        async with session_factory() as session:
            genres = await GenreService(session).save([{"name": f"Genre of {title}"}])
            item = {
                "id": song_id,
                "genre_ids": [genres[0].id],
                "file": FILE_REF,
            }
            await SongService(session).save([item])
            playlist = Playlist(name=f"Playlist of {title}")
            session.add(playlist)
            await session.flush()
            session.add(PlaylistSong(playlist_id=playlist.id, song_id=song_id, sort=0))
            await session.commit()
        return song_id

    async def count_rows(self, model: type, song_id: int) -> int:
        statement = select(func.count()).select_from(model)
        if model is Song:
            statement = statement.where(Song.id == song_id)
        else:
            statement = statement.where(model.song_id == song_id)
        async with session_factory() as session:
            return await session.scalar(statement)

    async def count_children(self, song_id: int) -> dict[str, int]:
        counts = {}
        for model in (Song, SongExternalId, ArtistSong, AlbumSong, GenreSong, PlaylistSong):
            counts[model.__name__] = await self.count_rows(model, song_id)
        return counts

    async def delete_songs(self, ids: list[int], trash: bool) -> None:
        async with session_factory() as session:
            await SongService(session).delete(ids, trash=trash)

    async def list_ids(self, filters: dict[str, Any]) -> tuple[list[int], int]:
        response = await self.client.request("QUERY", "/songs/list", json={"filter": {"filters": filters}})
        self.assertEqual(response.status_code, 200, msg=response.text)
        body = response.json()
        ids = []
        for item in body["items"]:
            ids.append(item["id"])
        return ids, body["total"]

    # endregion

    async def test_a_song_sent_to_the_trash_keeps_its_row_and_its_external_ids(self) -> None:
        song_id = await self.create_full_song("Song", "abc")

        await self.delete_songs([song_id], trash=True)

        song = await find_song(song_id)
        self.assertIsNotNone(song.deleted_at)
        self.assertIsNone(song.file)
        self.assertEqual(await self.count_rows(SongExternalId, song_id), 1)
        self.assertEqual(await self.count_rows(PlaylistSong, song_id), 0)
        self.assertIn(FILE_REF, self.queue.trash_refs)

    async def test_a_song_deleted_for_good_loses_its_row_and_everything_it_had(self) -> None:
        song_id = await self.create_full_song("Song", "abc")
        before = await self.count_children(song_id)
        self.assertEqual(before, {"Song": 1, "SongExternalId": 1, "ArtistSong": 1, "AlbumSong": 1, "GenreSong": 1,
                                  "PlaylistSong": 1})

        await self.delete_songs([song_id], trash=False)

        after = await self.count_children(song_id)
        self.assertEqual(after, {"Song": 0, "SongExternalId": 0, "ArtistSong": 0, "AlbumSong": 0, "GenreSong": 0,
                                 "PlaylistSong": 0})
        self.assertIn(FILE_REF, self.queue.trash_refs)

    async def test_a_song_in_the_trash_can_be_deleted_for_good(self) -> None:
        song_id = await self.create_full_song("Song", "abc")
        await self.delete_songs([song_id], trash=True)

        await self.delete_songs([song_id], trash=False)

        self.assertEqual(await self.count_rows(Song, song_id), 0)
        self.assertEqual(await self.count_rows(SongExternalId, song_id), 0)

    async def test_the_delete_route_sends_to_the_trash_unless_it_is_told_not_to(self) -> None:
        kept_id = await self.create_full_song("Kept", "kept")
        gone_id = await self.create_full_song("Gone", "gone")

        response = await self.client.request("DELETE", "/songs/delete", json={"ids": [kept_id]})
        self.assertEqual(response.status_code, 204, msg=response.text)
        response = await self.client.request("DELETE", "/songs/delete", json={"ids": [gone_id], "trash": False})
        self.assertEqual(response.status_code, 204, msg=response.text)

        self.assertIsNotNone((await find_song(kept_id)).deleted_at)
        self.assertIsNone(await find_song(gone_id))

    async def test_the_trash_filter_lists_only_the_deleted_songs_and_counts_them(self) -> None:
        live_id = await create_song("Live")
        trashed_id = await create_song("Trashed")
        other_trashed_id = await create_song("Other trashed")
        await save_song_values(trashed_id, {"deleted_at": TRASHED_AT})
        await save_song_values(other_trashed_id, {"deleted_at": TRASHED_AT})

        self.assertEqual(await self.list_ids({}), ([live_id], 1))
        self.assertEqual(await self.list_ids({"deleted": True}), ([other_trashed_id, trashed_id], 2))
        response = await self.client.request("QUERY", "/songs/list", json={"filter": {"filters": {"deleted": False}}})
        self.assertEqual(response.status_code, 422, msg=response.text)

    async def test_the_trash_filter_works_with_the_search_and_the_other_filters(self) -> None:
        trashed_id = await create_song("Trashed")
        await create_song("Trashed too but alive")
        await save_song_values(trashed_id, {"deleted_at": TRASHED_AT})

        response = await self.client.request("QUERY", "/songs/list",
                                             json={"filter": {"search": "trashed", "filters": {"deleted": True}}})
        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual([item["id"] for item in response.json()["items"]], [trashed_id])
        self.assertEqual(response.json()["total"], 1)

    async def test_a_song_a_module_can_download_is_restored_and_queued(self) -> None:
        song_id = await self.create_full_song("Song", "abc")
        await self.delete_songs([song_id], trash=True)
        await save_song_values(song_id, {"expires_at": datetime(2030, 1, 1)})

        response = await self.client.post("/songs/restore", json={"ids": [song_id]})

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), {"restored": [song_id], "not_downloadable": []})
        song = await find_song(song_id)
        self.assertIsNone(song.deleted_at)
        self.assertIsNone(song.expires_at)
        self.assertEqual(song.file_status, FileStatus.REQUESTED)
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.SONG_DOWNLOAD], [], 50)
        self.assertEqual([work.payload for work in works], [{"song_ids": [song_id]}])

    async def test_the_restored_songs_are_queued_in_one_work(self) -> None:
        first_id = await self.create_full_song("First", "abc")
        second_id = await self.create_full_song("Second", "def")
        await self.delete_songs([first_id, second_id], trash=True)

        response = await self.client.post("/songs/restore", json={"ids": [first_id, second_id]})

        self.assertEqual(response.status_code, 200, msg=response.text)
        async with session_factory() as session:
            works = await WorkService(session).find_waiting_works([WorkType.SONG_DOWNLOAD], [], 50)
        self.assertEqual([work.payload for work in works], [{"song_ids": [first_id, second_id]}])

    async def test_a_song_no_module_can_download_stays_in_the_trash(self) -> None:
        downloadable_id = await self.create_full_song("Song", "abc")
        local_id = await create_song("Local", None, None, None, [make_external_id(OTHER_KEY, "id", "local")])
        await self.delete_songs([downloadable_id, local_id], trash=True)

        response = await self.client.post("/songs/restore", json={"ids": [downloadable_id, local_id]})

        self.assertEqual(response.status_code, 200, msg=response.text)
        self.assertEqual(response.json(), {"restored": [downloadable_id], "not_downloadable": [local_id]})
        self.assertIsNone((await find_song(downloadable_id)).deleted_at)
        self.assertIsNotNone((await find_song(local_id)).deleted_at)

    async def test_a_song_that_is_not_in_the_trash_cannot_be_restored(self) -> None:
        song_id = await self.create_full_song("Song", "abc")
        file_status = (await find_song(song_id)).file_status

        response = await self.client.post("/songs/restore", json={"ids": [song_id]})

        self.assertEqual(response.status_code, 422, msg=response.text)
        self.assertEqual(response.json(), {"detail": f"Songs [{song_id}] are not in the trash"})
        self.assertEqual((await find_song(song_id)).file_status, file_status)

    async def test_restoring_a_missing_song_is_a_404(self) -> None:
        response = await self.client.post("/songs/restore", json={"ids": [999999]})

        self.assertEqual(response.status_code, 404, msg=response.text)

    async def test_restore_and_delete_need_the_edit_permission(self) -> None:
        song_id = await self.create_full_song("Song", "abc")
        await self.delete_songs([song_id], trash=True)
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])

        restore = await self.client.post("/songs/restore", json={"ids": [song_id]})
        delete = await self.client.request("DELETE", "/songs/delete", json={"ids": [song_id], "trash": False})

        self.assertEqual(restore.status_code, 403, msg=restore.text)
        self.assertEqual(delete.status_code, 403, msg=delete.text)
        self.assertIsNotNone((await find_song(song_id)).deleted_at)
