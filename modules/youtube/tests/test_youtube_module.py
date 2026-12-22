from ov_radio.testing.test_environment import TEMP_DIR

import io
import sys
import tarfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from sqlalchemy import select

from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.files.file_service import FileService
from ov_radio.testing.module_folders import load_module_folder
from ov_radio.testing.module_test_case import ModuleTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

from ..binaries.managed_archive import ManagedArchive
from ..songs.youtube_entry import YoutubeEntry
from ..songs.youtube_songs import YoutubeSongs
from ..ytdlp.ytdlp_sign_in_error import YtdlpSignInError

MODULE_DIR = Path(__file__).resolve().parents[1]
FAKE_YTDLP = Path(__file__).resolve().parent / "fixtures" / "fake_ytdlp.py"
MODULE_LOGGER = "ov_radio_loaded_modules.youtube"

SETTINGS = {
    "timeout_seconds": 30,
    "cookies": None,
    "update_interval_hours": 24,
    "js_runtime_enabled": False,
    "pot_provider": "none",
    "pot_provider_url": None,
    "pot_local_port": 4416,
    "cut_silence": False,
    "sponsorblock_categories": [],
}

# The instance of the run, the one ModuleTestCase puts in the registry
YOUTUBE = load_module_folder(MODULE_DIR).instance


def write_fake_ytdlp() -> Path:
    # The fixture behind a launcher the runner can start as a binary
    if sys.platform == "win32":
        launcher = TEMP_DIR / "yt-dlp.cmd"
        launcher.write_text(f'@"{sys.executable}" "{FAKE_YTDLP}" %*\r\n', encoding="utf-8")
        return launcher
    launcher = TEMP_DIR / "yt-dlp"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_YTDLP}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


class TestYoutubeReference(unittest.TestCase):

    def test_urls(self) -> None:
        cases = {
            "https://youtu.be/dQw4w9WgXcQ": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "music.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabcdefghijkl": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "dQw4w9WgXcQ": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "PLabcdefghijkl": "https://www.youtube.com/playlist?list=PLabcdefghijkl",
            "https://www.youtube.com/playlist?list=OLAK5uy_abcdefghijk": "https://www.youtube.com/playlist?list=OLAK5uy_abcdefghijk",
            "https://music.youtube.com/watch?list=RDAMVMdQw4w9WgXcQ": "https://www.youtube.com/playlist?list=RDAMVMdQw4w9WgXcQ",
            # A prefix the code does not know is still a playlist
            "https://www.youtube.com/playlist?list=LRabcdefghijklmnopqrstuvwxyz": "https://www.youtube.com/playlist?list=LRabcdefghijklmnopqrstuvwxyz",
            "LRabcdefghijklmnopqrstuvwxyz": "https://www.youtube.com/playlist?list=LRabcdefghijklmnopqrstuvwxyz",
        }
        for text, expected in cases.items():
            self.assertEqual(YOUTUBE.reference.build_url({"url": text}), expected, msg=text)
        self.assertEqual(YOUTUBE.reference.build_url({"video_id": "dQw4w9WgXcQ"}), "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(YOUTUBE.reference.build_url({"playlist_id": "PLabcdefghijkl"}), "https://www.youtube.com/playlist?list=PLabcdefghijkl")

    def test_other_site(self) -> None:
        with self.assertRaises(InvalidRefError):
            YOUTUBE.reference.build_url({"url": "https://vimeo.com/123"})


class TestYoutubeEntryVariant(unittest.TestCase):

    def test_the_mark_of_a_variant_leaves_the_title(self) -> None:
        cases = {
            "Nightcore - Bring Me Back To Life": ("Bring Me Back To Life", "nightcore"),
            "Song (Nightcore)": ("Song", "nightcore"),
            "Song [Daycore] (Lyrics)": ("Song (Lyrics)", "daycore"),
            "Song (Sped Up)": ("Song", "sped_up"),
            "Song - speed up": ("Song", "sped_up"),
            "Song (Slowed + Reverb)": ("Song", "slowed"),
            "Song [slowed down version]": ("Song", "slowed"),
        }
        for title, expected in cases.items():
            entry = YoutubeEntry({"id": "dQw4w9WgXcQ", "title": title})
            self.assertEqual((entry.build_title(), entry.build_variant()), expected, msg=title)
            self.assertEqual(entry.build_info_hint()["title"], expected[0], msg=title)

    def test_a_title_without_a_mark_is_kept(self) -> None:
        cases = ("Song", "Nightcore", "Slowly - Live", "The Nightcore Song")
        for title in cases:
            entry = YoutubeEntry({"id": "dQw4w9WgXcQ", "title": title})
            self.assertEqual((entry.build_title(), entry.build_variant()), (title, None), msg=title)

    def test_the_title_of_the_video_tells_the_variant_of_a_clean_track(self) -> None:
        entry = YoutubeEntry({"id": "dQw4w9WgXcQ", "title": "Nightcore - Song", "track": "Song"})

        self.assertEqual((entry.build_title(), entry.build_variant()), ("Song", "nightcore"))


class TestYtdlpClient(unittest.IsolatedAsyncioTestCase):
    # The real client and runner against the fixture

    async def asyncSetUp(self) -> None:
        launcher = write_fake_ytdlp()

        async def prepare_ytdlp(update_interval_hours: int) -> Path:
            return launcher

        patcher = mock.patch.object(YOUTUBE.binaries, "prepare_ytdlp", prepare_ytdlp)
        patcher.start()
        self.addCleanup(patcher.stop)
        await YOUTUBE.start_module()
        self.client = YOUTUBE.client
        self.cache_dir = TEMP_DIR / "cache"

    async def test_entries_as_they_come(self) -> None:
        entries = []
        with self.assertLogs(MODULE_LOGGER, level="DEBUG") as logs:
            async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", SETTINGS):
                entries.append(entry)
        self.assertEqual([entry.get_video_id() for entry in entries], ["aaaaaaaaaa0", "aaaaaaaaaa1", "aaaaaaaaaa2"])
        self.assertEqual(entries[0].build_title(), "Title 0 ñ")
        self.assertEqual(entries[0].build_info_hint()["artists"], ["Chan"])
        self.assertEqual(len(entries[2].build_title()), 255)

        # What yt-dlp said on stderr goes to the log of the module, at its level
        levels = []
        for record in logs.records:
            levels.append(record.levelname)
        self.assertIn("WARNING", levels)
        self.assertIn("DEBUG", levels)

    async def test_listing_errors(self) -> None:
        with self.assertRaises(YtdlpSignInError):
            async for entry in self.client.iterate_entries("https://www.youtube.com/watch?v=bot", SETTINGS):
                pass
        with self.assertRaisesRegex(RuntimeError, "does not exist"):
            async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=missing", SETTINGS):
                pass

    async def test_consumer_stops_early(self) -> None:
        stream = self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", SETTINGS)
        first = await anext(stream)
        await stream.aclose()
        self.assertEqual(first.get_video_id(), "aaaaaaaaaa0")

    async def test_download(self) -> None:
        path = await self.client.download_audio("aaaaaaaaaa0", self.cache_dir, SETTINGS)
        self.assertEqual(path, self.cache_dir / "aaaaaaaaaa0" / "aaaaaaaaaa0.webm")
        self.assertTrue(path.is_file())
        with self.assertLogs(MODULE_LOGGER, level="ERROR"):
            with self.assertRaisesRegex(PermanentError, "Video unavailable"):
                await self.client.download_audio("gone0000000", self.cache_dir, SETTINGS)

    async def test_download_cuts_the_sponsorblock_categories(self) -> None:
        settings = {**SETTINGS, "sponsorblock_categories": ["sponsor", "outro"]}
        ffmpeg_dir = TEMP_DIR / "ffmpeg"

        async def prepare_ffmpeg() -> Path:
            return ffmpeg_dir

        with mock.patch.object(self.client.binaries, "prepare_ffmpeg", prepare_ffmpeg):
            with mock.patch.object(self.client.runner, "run", wraps=self.client.runner.run) as run:
                await self.client.download_audio("aaaaaaaaaa0", self.cache_dir, settings)

        args = run.call_args.args[1]
        index = args.index("--sponsorblock-remove")
        self.assertEqual(args[index + 1], "sponsor,outro")
        index = args.index("--ffmpeg-location")
        self.assertEqual(args[index + 1], str(ffmpeg_dir))

    async def test_download_without_categories_cuts_nothing(self) -> None:
        with mock.patch.object(self.client.runner, "run", wraps=self.client.runner.run) as run:
            await self.client.download_audio("aaaaaaaaaa0", self.cache_dir, SETTINGS)

        self.assertNotIn("--sponsorblock-remove", run.call_args.args[1])


class FakeFetcher:
    # Writes the archive it was given instead of downloading

    def __init__(self, content: bytes) -> None:
        self.content = content

    async def fetch(self, url: str, target: Path) -> None:
        target.write_bytes(self.content)


class TestManagedArchive(unittest.IsolatedAsyncioTestCase):
    # The bin/ folder of an archive like the ffmpeg builds, as tar.xz and as zip

    def setUp(self) -> None:
        self.target = TEMP_DIR / "archive-bin" / "ffmpeg"
        self.addCleanup(self.remove_target)

    def remove_target(self) -> None:
        for path in sorted(self.target.parent.rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink()

    async def test_a_tar_xz_member_is_unpacked(self) -> None:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
            info = tarfile.TarInfo("ffmpeg-build/bin/ffmpeg")
            info.size = 2
            archive.addfile(info, io.BytesIO(b"ff"))
        await self.assert_unpacked(buffer.getvalue())

    async def test_a_zip_member_is_unpacked(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("ffmpeg-build/bin/ffmpeg", b"ff")
        await self.assert_unpacked(buffer.getvalue())

    async def assert_unpacked(self, content: bytes) -> None:
        managed = ManagedArchive(FakeFetcher(content), self.target, "https://example.com/ffmpeg", "bin")
        path = await managed.ensure()
        self.assertEqual((path / "ffmpeg").read_bytes(), b"ff")
        self.assertEqual(sorted(child.name for child in self.target.parent.iterdir()), ["ffmpeg"])


# What the fake listing gives for each key
ENTRIES = {
    "v1": {"id": "aaaaaaaaaa1", "title": "Artist One - Song One (Official Video)", "duration": 201.4, "channel": "ArtistOneVEVO"},
    "v2": {"id": "aaaaaaaaaa2", "title": "[Private video]"},
    "v3": {"id": "aaaaaaaaaa3", "title": "Breaks once", "channel": "Ch3"},
    "v4": {"id": "aaaaaaaaaa4", "title": "raw title v4"},
    "v5": {"id": "aaaaaaaaaa5", "title": "deleted by user"},
    "v7": {"id": "aaaaaaaaaa7", "title": "bot check"},
}


class TestYoutubeDownloads(ModuleTestCase):
    # Downloads through the download worker, with yt-dlp and the staging faked
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()

        self.listing = []
        self.broken_ids = set()
        self.downloads = []

        async def iterate_entries(url, settings):
            for key in self.listing:
                yield YoutubeEntry(dict(ENTRIES[key]))

        async def download_audio(video_id, cache_dir, settings):
            self.downloads.append(video_id)
            if video_id in self.broken_ids:
                raise RuntimeError("yt-dlp exited with 1: ERROR: fake")
            if video_id == "aaaaaaaaaa7":
                raise YtdlpSignInError("YouTube asks for a sign-in: fake")
            return cache_dir / (video_id + ".webm")

        async def stage(file_service, local):
            return "temp://" + local.stem + ".opus"

        patchers = [
            mock.patch.object(self.module.client, "iterate_entries", iterate_entries),
            mock.patch.object(self.module.client, "download_audio", download_audio),
            mock.patch.object(FileService, "stage", stage),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def run_download(self, keys: list[str], ref: dict) -> int:
        self.listing = keys
        async with session_factory() as session:
            item = {
                "type": WorkType.DOWNLOAD,
                "payload": {"type": "youtube.com", "ref": ref},
                "run_at": utc_now(),
            }
            works = await WorkService(session).save([item])
        await get_download_worker().run_work(works[0].id)
        return works[0].id

    async def find_songs(self) -> dict[str, Song]:
        async with session_factory() as session:
            songs = (await session.scalars(select(Song))).all()
        songs_by_title = {}
        for song in songs:
            songs_by_title[song.title] = song
        return songs_by_title

    async def find_work(self, work_id: int) -> Work | None:
        async with session_factory() as session:
            return await session.get(Work, work_id)

    async def find_meta_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_waiting_works([WorkType.META], [], 50)

    async def save_existing_songs(self) -> None:
        # One finished and fixed by hand, one the user deleted
        manual = {
            "provider": "youtube.com",
            "key_type": "id",
            "source": "manual",
        }
        async with session_factory() as session:
            song_service = SongService(session)
            items = [
                {"title": "Hand fixed", "origin": SongOrigin.UPLOAD, "file_status": FileStatus.PLACED,
                 "info_status": InfoStatus.TAGGED, "external_ids": [{**manual, "external_id": "aaaaaaaaaa4"}]},
                {"title": "Gone", "origin": SongOrigin.UPLOAD, "file_status": FileStatus.PLACED,
                 "info_status": InfoStatus.TAGGED, "external_ids": [{**manual, "external_id": "aaaaaaaaaa5"}]},
            ]
            songs = await song_service.save(items)
            await song_service.delete([songs[1].id])

    async def test_playlist_download(self) -> None:
        await self.save_existing_songs()
        self.broken_ids.add("aaaaaaaaaa3")
        work_id = await self.run_download(["v1", "v2", "v3", "v4", "v5"], {"url": "PLabcdefghijkl"})

        # The new ones downloaded, the private one, the known one and the deleted one not
        self.assertEqual(self.downloads, ["aaaaaaaaaa1", "aaaaaaaaaa3"])
        songs = await self.find_songs()
        good = songs["Artist One - Song One (Official Video)"]
        self.assertEqual(good.file_status, FileStatus.PENDING)
        self.assertEqual(good.info_status, InfoStatus.PENDING)
        self.assertEqual(good.file, "temp://aaaaaaaaaa1.opus")
        self.assertEqual(good.info_hint["artists"], ["ArtistOneVEVO"])
        self.assertEqual(songs["Breaks once"].file_status, FileStatus.FAILED)
        self.assertEqual(songs["Breaks once"].module_comments, {"youtube": "yt-dlp exited with 1: ERROR: fake"})
        self.assertIsNone(good.module_comments)
        self.assertNotIn("[Private video]", songs)
        self.assertEqual(songs["Hand fixed"].file_status, FileStatus.PLACED)
        self.assertEqual(songs["Hand fixed"].info_status, InfoStatus.TAGGED)
        self.assertIsNotNone(songs["Gone"].deleted_at)

        # The download is done; only the song downloaded now waits for meta, in one work with every module
        self.assertIsNone(await self.find_work(work_id))
        meta_works = await self.find_meta_works()
        self.assertEqual(len(meta_works), 1)
        self.assertEqual(meta_works[0].payload, {"song_ids": [good.id], "modules": []})

        # A second run that downloads nothing new makes no work for meta
        await self.run_download(["v1"], {"url": "PLabcdefghijkl"})
        self.assertEqual(self.downloads, ["aaaaaaaaaa1", "aaaaaaaaaa3"])
        self.assertEqual(len(await self.find_meta_works()), 1)

    async def test_a_video_another_flow_saved_meanwhile_is_that_song(self) -> None:
        # The listing looked before the other flow saved: reserving hands back the song the database already keeps
        item = {
            "title": "First",
            "origin": SongOrigin.UPLOAD,
            "file_status": FileStatus.PENDING,
            "info_status": InfoStatus.PENDING,
            "external_ids": [{"provider": "youtube.com", "key_type": "id", "external_id": "aaaaaaaaaa1", "source": "test"}],
        }
        async with session_factory() as session:
            existing = (await SongService(session).save([item]))[0]

        async with session_factory() as session:
            youtube_songs = YoutubeSongs(None, session, TEMP_DIR, SETTINGS, "youtube", None)
            entry = YoutubeEntry({"id": "aaaaaaaaaa1", "title": "Again"})
            song = await youtube_songs.reserve_song(entry, "aaaaaaaaaa1", SongOrigin.UPLOAD)

        self.assertEqual(song.id, existing.id)
        self.assertEqual(song.title, "First")
        self.assertEqual(len(await self.find_songs()), 1)

    async def test_failed_song_downloads_again(self) -> None:
        self.broken_ids.add("aaaaaaaaaa3")
        await self.run_download(["v3"], {"url": "PLabcdefghijkl"})
        self.broken_ids.clear()
        await self.run_download(["v1", "v3"], {"url": "PLabcdefghijkl"})

        self.assertEqual(self.downloads, ["aaaaaaaaaa3", "aaaaaaaaaa1", "aaaaaaaaaa3"])
        songs = await self.find_songs()
        self.assertEqual(songs["Breaks once"].file_status, FileStatus.PENDING)
        self.assertIsNone(songs["Breaks once"].module_comments)
        self.assertEqual(len(songs), 2)

    async def test_requested_song_downloads_again(self) -> None:
        await self.save_requested_song()
        await self.run_download(["v1"], {"url": "PLabcdefghijkl"})

        self.assertEqual(self.downloads, ["aaaaaaaaaa1"])
        songs = await self.find_songs()
        self.assertEqual(songs["Asked again"].file_status, FileStatus.PENDING)
        self.assertEqual(songs["Asked again"].file, "temp://aaaaaaaaaa1.opus")

    async def save_requested_song(self) -> None:
        external_id = {
            "provider": "youtube.com",
            "key_type": "id",
            "source": "youtube",
            "external_id": "aaaaaaaaaa1",
        }
        async with session_factory() as session:
            item = {
                "title": "Asked again",
                "origin": SongOrigin.UPLOAD,
                "file_status": FileStatus.REQUESTED,
                "info_status": InfoStatus.TAGGED,
                "external_ids": [external_id],
            }
            await SongService(session).save([item])

    async def test_build_song_source_makes_a_source_of_the_video(self) -> None:
        source = self.module.build_song_source("youtube.com", "id", "aaaaaaaaaa1")

        expected = {
            "type": "youtube.com",
            "ref": {"url": "https://www.youtube.com/watch?v=aaaaaaaaaa1"},
            "options": {},
        }
        self.assertEqual(source, expected)

    async def test_sign_in_stops_the_source(self) -> None:
        with self.assertLogs("ov_radio.workers", level="ERROR"):
            work_id = await self.run_download(["v7", "v1"], {"video_id": "aaaaaaaaaa7"})

        self.assertEqual(self.downloads, ["aaaaaaaaaa7"])
        songs = await self.find_songs()
        self.assertEqual(songs["bot check"].file_status, FileStatus.FAILED)
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 1)
        self.assertIn("sign-in", work.last_error)

    async def test_other_site_drops_the_work_at_once(self) -> None:
        # A ref the module cannot read is not tried again
        with self.assertLogs("ov_radio.workers", level="ERROR") as logs:
            work_id = await self.run_download([], {"url": "https://vimeo.com/123"})
        self.assertIsNone(await self.find_work(work_id))
        self.assertIn("dropped after 1 attempts: Not a YouTube video or playlist", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
