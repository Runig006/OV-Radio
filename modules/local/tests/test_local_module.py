from ov_radio.testing.test_environment import TEMP_DIR

import hashlib
import shutil
import unittest
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ov_radio.database.sessions import session_factory
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.models.user import User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.uploads.upload_store import get_upload_store
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio
from ov_radio.testing.module_test_case import ModuleTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

from ..local_songs import KEY_TYPE, PROVIDER

MODULE_DIR = Path(__file__).resolve().parents[1]
FILES_DIR = TEMP_DIR / "local-files"


async def stream_bytes(content: bytes) -> AsyncIterator[bytes]:
    yield content


async def upload_file(file_name: str, content: bytes) -> str:
    # A finished upload, as /uploads leaves it
    store = get_upload_store()
    upload_id = await store.create_upload(file_name, len(content))
    await store.append_stream(upload_id, 0, stream_bytes(content))
    return upload_id


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestLocalModule(ModuleTestCase):
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        shutil.rmtree(FILES_DIR, ignore_errors=True)
        FILES_DIR.mkdir(parents=True)

    def make_tagged_audio(self, name: str, title: str, artist: str, album: str) -> bytes:
        args = ["-c:a", "libmp3lame", "-metadata", "title=" + title, "-metadata", "artist=" + artist,
                "-metadata", "album=" + album, "-metadata", "track=3"]
        return make_audio(FILES_DIR / name, args).read_bytes()

    async def run_download(self, upload_ids: list[str]) -> Work:
        # The import of the uploads, as the panel of downloads asks for it, run to its end; answers it with its result
        files = []
        for upload_id in upload_ids:
            files.append({"id": upload_id})
        source = {
            "type": "local",
            "ref": {
                "files": files,
            },
            "options": {},
        }
        await get_download_worker().queue_source(source, None, None)
        await self.run_due_works()
        async with session_factory() as session:
            statement = select(Work.id).where(Work.type == WorkType.IMPORT).order_by(Work.id.desc()).limit(1)
            import_id = await session.scalar(statement)
            return (await WorkService(session).find_by_ids([import_id]))[0]

    async def find_songs(self) -> list[Song]:
        list_filter = {
            "sort": "created_at",
        }
        async with session_factory() as session:
            result = await SongService(session).list_models(list_filter, {})
        return result["items"]

    async def count_meta_works(self) -> int:
        # The meta works the imports made, open or ended
        async with session_factory() as session:
            return await session.scalar(select(func.count(Work.id)).where(Work.type == WorkType.META))

    def test_a_ref_without_uploads_that_are_finished_audio_is_refused(self) -> None:
        with self.assertRaisesRegex(InvalidRefError, "No files to add"):
            self.module.check_ref("local", {})
        with self.assertRaisesRegex(InvalidRefError, "No files to add"):
            self.module.check_ref("local", {"files": [{"name": "x"}]})
        with self.assertRaisesRegex(InvalidRefError, "does not exist"):
            self.module.check_ref("local", {"files": [{"id": "0" * 32}]})

    async def test_an_unfinished_upload_or_one_without_audio_is_refused(self) -> None:
        store = get_upload_store()
        unfinished_id = await store.create_upload("half.mp3", 100)
        with self.assertRaisesRegex(InvalidRefError, "is not finished"):
            self.module.check_ref("local", {"files": [{"id": unfinished_id}]})
        text_id = await upload_file("notes.txt", b"just some words")
        with self.assertRaisesRegex(InvalidRefError, "notes.txt has no audio"):
            self.module.check_ref("local", {"files": [{"id": text_id}]})

    async def test_the_files_of_a_playlist_are_imported_once_and_a_second_sync_keeps_the_songs(self) -> None:
        # The uploads go away once imported: the source says so and the playlist stays as it was, even with sync_deletes
        upload_id = await upload_file("song.mp3", self.make_tagged_audio("song.mp3", "Uno", "Ada", "Primero"))
        source = {
            "type": "local",
            "module": "local",
            "ref": {
                "files": [{"id": upload_id}],
            },
            "options": {},
            "sync_deletes": True,
            "sync_interval_hours": None,
        }
        playlist = await self.save_playlist(source)
        for error_text in (None, "does not exist"):
            await get_download_worker().queue_source_syncs(playlist.id, playlist.sources)
            await self.run_due_works()

            async with session_factory() as session:
                stored = (await PlaylistService(session).find_by_ids([playlist.id]))[0]
            self.assertEqual(len(stored.playlist_songs), 1)
            if error_text is None:
                self.assertIsNone(stored.sources[0]["last_error"])
            else:
                self.assertIn(error_text, stored.sources[0]["last_error"])

    async def save_playlist(self, source: dict[str, Any]) -> Playlist:
        async with session_factory() as session:
            user = User(name="owner", password="test")
            session.add(user)
            await session.commit()
            item = {
                "name": "Playlist",
                "sources": [source],
                "users": [{"user_id": user.id, "can_edit": True}],
            }
            return (await PlaylistService(session).save([item]))[0]

    async def test_a_tagged_file_becomes_a_staged_song_with_its_catalog(self) -> None:
        content = self.make_tagged_audio("song.mp3", "Entre dos tierras", "Héroes del Silencio", "Senderos de traición")
        upload_id = await upload_file("song.mp3", content)

        imported = await self.run_download([upload_id])

        songs = await self.find_songs()
        self.assertEqual(len(songs), 1)
        song = songs[0]
        self.assertEqual(song.title, "Entre dos tierras")
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(song.info_status, InfoStatus.PENDING)
        self.assertTrue(song.file.startswith("temp://"))
        self.assertEqual(song.artist_songs[0].artist.name, "Héroes del Silencio")
        self.assertEqual(song.get_primary_album_song().album.name, "Senderos de traición")
        self.assertEqual(song.get_primary_album_song().track, 3)
        external_ids = []
        for external_id in song.external_ids:
            external_ids.append((external_id.provider, external_id.key_type, external_id.external_id))
        self.assertEqual(external_ids, [(PROVIDER, KEY_TYPE, hashlib.md5(content).hexdigest())])

        # The upload is done with, and the import ended with the new song after its meta
        with self.assertRaises(LookupError):
            get_upload_store().read_upload(upload_id)
        self.assertEqual(await self.count_meta_works(), 1)
        imported_song = {
            "song_id": song.id,
            "external_id": {
                "provider": PROVIDER,
                "key_type": KEY_TYPE,
                "external_id": hashlib.md5(content).hexdigest(),
            },
        }
        expected_result = {
            "songs": [imported_song],
            "downloaded_ids": [song.id],
        }
        self.assertEqual(imported.result, expected_result)
        self.assertIsNone(imported.run_at)

    async def test_the_same_file_twice_is_the_same_song(self) -> None:
        content = self.make_tagged_audio("song.mp3", "Twice", "Artist", "Album")
        await self.run_download([await upload_file("song.mp3", content)])
        await self.run_download([await upload_file("copy.mp3", content)])

        self.assertEqual(len(await self.find_songs()), 1)
        self.assertEqual(await self.count_meta_works(), 1)

    async def test_two_files_of_the_same_artist_and_album_share_their_rows(self) -> None:
        first = self.make_tagged_audio("first.mp3", "First", "Héroes del Silencio", "Avalancha")
        second = self.make_tagged_audio("second.mp3", "Second", "heroes del silencio", "AVALANCHA")
        await self.run_download([await upload_file("first.mp3", first)])
        await self.run_download([await upload_file("second.mp3", second)])

        songs = await self.find_songs()
        self.assertEqual(len(songs), 2)
        artist_ids = set()
        album_ids = set()
        for song in songs:
            artist_ids.add(song.artist_songs[0].artist_id)
            album_ids.add(song.get_primary_album_song().album_id)
        self.assertEqual(len(artist_ids), 1)
        self.assertEqual(len(album_ids), 1)

    async def test_an_archive_gives_a_song_per_audio_file_in_natural_order(self) -> None:
        first = self.make_tagged_audio("first.mp3", "Second track", "Artist", "Album")
        second = self.make_tagged_audio("second.mp3", "Tenth track", "Artist", "Album")
        archive_path = FILES_DIR / "album.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("Album/10 - tenth.mp3", second)
            archive.writestr("Album/2 - second.mp3", first)
            archive.writestr("Album/cover.txt", b"not audio")
        upload_id = await upload_file("album.zip", archive_path.read_bytes())

        await self.run_download([upload_id])

        titles = []
        for song in await self.find_songs():
            titles.append(song.title)
        self.assertEqual(titles, ["Second track", "Tenth track"])


if __name__ == "__main__":
    unittest.main()
