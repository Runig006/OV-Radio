from ov_radio.testing.test_environment import TEMP_DIR

import asyncio
import io
import sys
import tarfile
import unittest
import zipfile
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest import mock

from sqlalchemy import select

from ov_radio.database.base import utc_now
from ov_radio.database.sessions import engine, session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module_blocks import ModuleBlocks
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.files.file_service import FileService
from ov_radio.testing.module_folders import load_module_folder
from ov_radio.testing.module_test_case import ModuleTestCase
from ov_radio.workers.pipelines.download_worker import get_download_worker

from ..binaries.managed_archive import ManagedArchive
from ..songs.youtube_entry import YoutubeEntry
from ..songs.youtube_songs import YoutubeSongs
from ..ytdlp.ytdlp_gate import YtdlpGate
from ..ytdlp.ytdlp_sign_in_error import YtdlpSignInError

MODULE_DIR = Path(__file__).resolve().parents[1]
FAKE_YTDLP = Path(__file__).resolve().parent / "fixtures" / "fake_ytdlp.py"
MODULE_LOGGER = "ov_radio_loaded_modules.youtube"

SETTINGS = {
    "timeout_seconds": 30,
    "wait_seconds": 0,
    "update_interval_hours": 24,
    "js_runtime_enabled": False,
    "pot_provider": "none",
    "pot_provider_url": None,
    "pot_local_port": 4416,
    "cut_silence": False,
    "sponsorblock_categories": [],
}

# A call without account: what the client needs of it is the settings
CALL = ModuleContext(None, SETTINGS, {"youtube": None}, None)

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


class FakeGateTime:
    # The clock and the sleep of a gate. The sleep only records how long it was asked and waits for the test to let it go,
    # so no time passes unless the test moves self.now

    def __init__(self, is_open: bool = True) -> None:
        self.now = 1000.0
        self.delays: list[float] = []
        self.resume = asyncio.Event()
        if is_open:
            self.resume.set()

    def read_clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        await self.resume.wait()


async def let_tasks_run() -> None:
    for turn in range(5):
        await asyncio.sleep(0)


class TestYtdlpGate(unittest.IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.time = FakeGateTime()
        self.gate = YtdlpGate(self.time.read_clock, self.time.sleep)

    async def test_the_starts_are_spaced_by_the_wait(self) -> None:
        await self.gate.wait_turn(5)
        await self.gate.wait_turn(5)
        await self.gate.wait_turn(5)

        self.assertEqual(self.time.delays, [5, 10])

    async def test_a_call_after_the_wait_has_passed_does_not_wait(self) -> None:
        await self.gate.wait_turn(5)
        self.time.now += 5

        await self.gate.wait_turn(5)

        self.assertEqual(self.time.delays, [])

    async def test_a_wait_of_zero_spaces_nothing(self) -> None:
        for call in range(4):
            await self.gate.wait_turn(0)

        self.assertEqual(self.time.delays, [])

    async def test_the_calls_of_parallel_works_are_spaced_too(self) -> None:
        tasks = []
        for call in range(4):
            tasks.append(asyncio.create_task(self.gate.wait_turn(5)))
        await asyncio.gather(*tasks)

        self.assertEqual(sorted(self.time.delays), [5, 10, 15])

    async def test_the_gate_holds_no_lock_while_the_others_sleep(self) -> None:
        # The first call does not wait for the ones that sleep after it
        time = FakeGateTime(is_open=False)
        gate = YtdlpGate(time.read_clock, time.sleep)
        await gate.wait_turn(5)
        sleeper = asyncio.create_task(gate.wait_turn(5))
        await let_tasks_run()

        time.now += 100
        await asyncio.wait_for(gate.wait_turn(5), 5)

        time.resume.set()
        await sleeper
        self.assertEqual(time.delays, [5])

    async def test_a_cancelled_last_waiter_gives_its_turn_back(self) -> None:
        time = FakeGateTime(is_open=False)
        gate = YtdlpGate(time.read_clock, time.sleep)
        await gate.wait_turn(5)
        second = asyncio.create_task(gate.wait_turn(5))
        third = asyncio.create_task(gate.wait_turn(5))
        await let_tasks_run()

        third.cancel()
        await asyncio.gather(third, return_exceptions=True)
        fourth = asyncio.create_task(gate.wait_turn(5))
        await let_tasks_run()

        time.resume.set()
        await asyncio.gather(second, fourth)
        self.assertEqual(time.delays, [5, 10, 10])

    async def test_a_cancelled_waiter_in_the_middle_does_not_break_the_gate(self) -> None:
        time = FakeGateTime(is_open=False)
        gate = YtdlpGate(time.read_clock, time.sleep)
        await gate.wait_turn(5)
        second = asyncio.create_task(gate.wait_turn(5))
        third = asyncio.create_task(gate.wait_turn(5))
        await let_tasks_run()

        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
        fourth = asyncio.create_task(gate.wait_turn(5))
        await let_tasks_run()

        # The ones after it keep their turns: nobody starts earlier than the wait after the one before
        time.resume.set()
        await asyncio.gather(third, fourth)
        self.assertEqual(time.delays, [5, 10, 15])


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
            "Nightcore → Song": ("Song", "nightcore"),
            "Song - Nightcore - HD": ("Song - HD", "nightcore"),
        }
        for title, expected in cases.items():
            entry = YoutubeEntry({"id": "dQw4w9WgXcQ", "title": title})
            self.assertEqual((entry.build_title(), entry.build_variant()), expected, msg=title)
            self.assertEqual(entry.build_info_hint()["title"], expected[0], msg=title)

    def test_a_title_without_a_mark_is_kept(self) -> None:
        cases = ("Song", "Nightcore", "Slowly - Live", "The Nightcore Song", "Song - Nightcore Zodiac")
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
        # No block of an earlier test: the client reads the blocks of the registry when the module starts
        get_module_registry().blocks = ModuleBlocks()
        await YOUTUBE.start_module(CALL)
        self.client = YOUTUBE.client
        self.cache_dir = TEMP_DIR / "cache"

    async def test_entries_as_they_come(self) -> None:
        entries = []
        with self.assertLogs(MODULE_LOGGER, level="DEBUG") as logs:
            async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", CALL):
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
        # The module is imported twice in a run: by the registry as ov_radio_loaded_modules.youtube and by this test as
        # modules.youtube, so the YtdlpSignInError of this file is another class than the one the client raises. What
        # both share is the core class it extends
        with self.assertRaisesRegex(ModuleBlockedError, "sign-in") as raised:
            async for entry in self.client.iterate_entries("https://www.youtube.com/watch?v=bot", CALL):
                pass
        self.assertEqual(type(raised.exception).__name__, "YtdlpSignInError")
        with self.assertRaisesRegex(RuntimeError, "does not exist"):
            async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=missing", CALL):
                pass

    async def test_the_calls_to_youtube_wait_their_turn(self) -> None:
        # The listing and the download share the gate: the second starts the wait after the first
        time = FakeGateTime()
        self.client.gate = YtdlpGate(time.read_clock, time.sleep)
        call = ModuleContext(None, {**SETTINGS, "wait_seconds": 5}, {"youtube": None}, None)

        async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", call):
            pass
        await self.client.download_audio("aaaaaaaaaa0", replace(call, cache_dir=self.cache_dir))

        self.assertEqual(time.delays, [5])

    async def test_a_call_that_waited_finds_the_block_and_does_not_start(self) -> None:
        # The block came while it waited in the gate
        registry = get_module_registry()

        async def sleep_while_blocked(seconds: float) -> None:
            registry.blocks.register_refusal(YOUTUBE.name, None, 1, "YouTube asks for a sign-in: fake")

        time = FakeGateTime()
        self.client.gate = YtdlpGate(time.read_clock, sleep_while_blocked)
        call = ModuleContext(None, {**SETTINGS, "wait_seconds": 5}, {"youtube": None}, None)
        await self.client.gate.wait_turn(5)

        with mock.patch.object(self.client.runner, "start", wraps=self.client.runner.start) as start:
            with mock.patch.object(self.client.runner, "run", wraps=self.client.runner.run) as run:
                with self.assertRaisesRegex(ModuleBlockedError, "sign-in"):
                    async for entry in self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", call):
                        pass
                with self.assertRaisesRegex(ModuleBlockedError, "sign-in"):
                    await self.client.download_audio("aaaaaaaaaa0", replace(call, cache_dir=self.cache_dir))

        start.assert_not_called()
        run.assert_not_called()

    async def test_consumer_stops_early(self) -> None:
        stream = self.client.iterate_entries("https://www.youtube.com/playlist?list=PLx", CALL)
        first = await anext(stream)
        await stream.aclose()
        self.assertEqual(first.get_video_id(), "aaaaaaaaaa0")

    async def test_download(self) -> None:
        path = await self.client.download_audio("aaaaaaaaaa0", replace(CALL, cache_dir=self.cache_dir))
        self.assertEqual(path, self.cache_dir / "aaaaaaaaaa0" / "aaaaaaaaaa0.webm")
        self.assertTrue(path.is_file())
        with self.assertLogs(MODULE_LOGGER, level="ERROR"):
            with self.assertRaisesRegex(PermanentError, "Video unavailable"):
                await self.client.download_audio("gone0000000", replace(CALL, cache_dir=self.cache_dir))

    async def test_download_cuts_the_sponsorblock_categories(self) -> None:
        call = ModuleContext(None, {**SETTINGS, "sponsorblock_categories": ["sponsor", "outro"]}, {"youtube": None}, None)
        ffmpeg_dir = TEMP_DIR / "ffmpeg"

        async def prepare_ffmpeg() -> Path:
            return ffmpeg_dir

        with mock.patch.object(self.client.binaries, "prepare_ffmpeg", prepare_ffmpeg):
            with mock.patch.object(self.client.runner, "run", wraps=self.client.runner.run) as run:
                await self.client.download_audio("aaaaaaaaaa0", replace(call, cache_dir=self.cache_dir))

        args = run.call_args.args[1]
        index = args.index("--sponsorblock-remove")
        self.assertEqual(args[index + 1], "sponsor,outro")
        index = args.index("--ffmpeg-location")
        self.assertEqual(args[index + 1], str(ffmpeg_dir))

    async def test_download_without_categories_cuts_nothing(self) -> None:
        with mock.patch.object(self.client.runner, "run", wraps=self.client.runner.run) as run:
            await self.client.download_audio("aaaaaaaaaa0", replace(CALL, cache_dir=self.cache_dir))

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
        self.listings = 0
        # Connections of the pool in use each time YouTube is waited for
        self.held_counts = []
        # The song the next download deletes while it runs, and whether it goes to the trash
        self.deleted_on_download: tuple[int, bool] | None = None
        # YouTube takes the calls for a bot until the test says it does not
        self.is_bot = True

        async def iterate_entries(url, call):
            self.listings += 1
            for key in self.listing:
                self.held_counts.append(engine.pool.checkedout())
                yield YoutubeEntry(dict(ENTRIES[key]))
            self.held_counts.append(engine.pool.checkedout())

        async def download_audio(video_id, context):
            self.downloads.append(video_id)
            self.held_counts.append(engine.pool.checkedout())
            if self.deleted_on_download is not None:
                song_id, trash = self.deleted_on_download
                self.deleted_on_download = None
                async with session_factory() as session:
                    await SongService(session).delete([song_id], trash=trash)
            if video_id in self.broken_ids:
                raise RuntimeError("yt-dlp exited with 1: ERROR: fake")
            if video_id == "aaaaaaaaaa7" and self.is_bot:
                raise YtdlpSignInError("YouTube asks for a sign-in: fake")
            return context.get_cache_dir() / (video_id + ".webm")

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

    async def run_download(self, keys: list[str], ref: dict, hint: SongHint | None = None) -> int:
        self.listing = keys
        payload = {
            "source": {
                "type": "youtube.com",
                "ref": ref,
                "options": {},
            },
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "hint": None,
            "account_user_id": None,
        }
        if hint is not None:
            payload["hint"] = hint.to_payload()
        async with session_factory() as session:
            item = {
                "type": WorkType.DOWNLOAD,
                "payload": payload,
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

    async def find_work(self, work_id: int) -> Work:
        async with session_factory() as session:
            return (await WorkService(session).find_by_ids([work_id]))[0]

    async def find_downloaded_ids(self, work_id: int) -> list[int]:
        # The songs the download that ended downloaded now, the ones that go to meta
        work = await self.find_work(work_id)
        self.assertIsNone(work.run_at)
        return work.result["downloaded_ids"]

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
            await song_service.delete([songs[1].id], trash=True)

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

        # The download is done; only the song downloaded now is given back as downloaded, the one for meta
        self.assertEqual(await self.find_downloaded_ids(work_id), [good.id])

        # A second run that downloads nothing new gives back nothing downloaded
        second_id = await self.run_download(["v1"], {"url": "PLabcdefghijkl"})
        self.assertEqual(self.downloads, ["aaaaaaaaaa1", "aaaaaaaaaa3"])
        self.assertEqual(await self.find_downloaded_ids(second_id), [])

    async def test_no_connection_is_held_while_youtube_is_waited_for(self) -> None:
        # Six waits for the listing, one before each video and one for its end, and two downloads
        await self.save_existing_songs()
        self.broken_ids.add("aaaaaaaaaa3")
        await self.run_download(["v1", "v2", "v3", "v4", "v5"], {"url": "PLabcdefghijkl"})
        self.assertEqual(self.held_counts, [0] * 8)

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
            youtube_songs = YoutubeSongs(None, ModuleContext(session, SETTINGS, {"youtube": None}, TEMP_DIR), "youtube", None)
            entry = YoutubeEntry({"id": "aaaaaaaaaa1", "title": "Again"})
            song = await youtube_songs.reserve_song(entry, "aaaaaaaaaa1", SongOrigin.UPLOAD, None)

        self.assertEqual(song.id, existing.id)
        self.assertEqual(song.title, "First")
        self.assertEqual(len(await self.find_songs()), 1)

    async def test_a_new_video_of_a_source_found_with_a_hint_is_named_by_the_hint(self) -> None:
        hint = SongHint(
            title="Song One",
            artists=["Artist One"],
            album="Album",
            external_ids=[SongExternalId(provider="youtube.com", key_type="id", external_id="aaaaaaaaaa1", source="youtube")],
        )

        await self.run_download(["v1"], {"video_id": "aaaaaaaaaa1"}, hint)

        songs = await self.find_songs()
        self.assertEqual(list(songs), ["Song One"])
        self.assertEqual(songs["Song One"].info_hint, {
            "title": "Song One",
            "artists": ["Artist One"],
            "album": "Album",
        })

    async def test_a_hint_of_another_video_names_nothing(self) -> None:
        hint = SongHint(
            title="Other",
            external_ids=[SongExternalId(provider="youtube.com", key_type="id", external_id="other000000", source="youtube")],
        )

        await self.run_download(["v1"], {"url": "PLabcdefghijkl"}, hint)

        self.assertEqual(list(await self.find_songs()), ["Artist One - Song One (Official Video)"])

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

    async def test_sign_in_blocks_the_module_and_stops_the_source(self) -> None:
        # The song is not failed, it is still asked for; the work spends no attempt and waits for the end of the block
        with self.assertLogs("ov_radio.modules.module_blocks", level="ERROR") as logs:
            work_id = await self.run_download(["v7", "v1"], {"video_id": "aaaaaaaaaa7"})

        self.assertEqual(self.downloads, ["aaaaaaaaaa7"])
        songs = await self.find_songs()
        self.assertEqual(list(songs), ["bot check"])
        self.assertEqual(songs["bot check"].file_status, FileStatus.REQUESTED)
        self.assertIn("sign-in", songs["bot check"].module_comments["youtube"])
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 0)
        self.assertIn("sign-in", work.last_error)
        block = get_module_registry().blocks.find_block("youtube", None)
        self.assertEqual(block.count, 1)
        self.assertEqual(work.run_at, block.blocked_until)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("blocked until", logs.records[0].getMessage())

    async def test_the_requested_song_is_downloaded_on_the_retry(self) -> None:
        work_id = await self.run_download(["v7", "v1"], {"video_id": "aaaaaaaaaa7"})
        self.is_bot = False

        # The account was connected: the block goes away and the next download is the probe
        get_module_registry().blocks.remove_block("youtube")
        await get_download_worker().run_work(work_id)

        self.assertEqual(self.downloads, ["aaaaaaaaaa7", "aaaaaaaaaa7", "aaaaaaaaaa1"])
        songs = await self.find_songs()
        self.assertEqual(songs["bot check"].file_status, FileStatus.PENDING)
        self.assertEqual(songs["bot check"].file, "temp://aaaaaaaaaa7.opus")
        self.assertIsNone(songs["bot check"].module_comments)
        self.assertEqual(songs["Artist One - Song One (Official Video)"].file_status, FileStatus.PENDING)
        self.assertEqual(len(await self.find_downloaded_ids(work_id)), 2)
        self.assertIsNone(get_module_registry().blocks.find_block("youtube", None))

    async def test_a_blocked_module_is_not_called_by_the_works_that_follow(self) -> None:
        get_module_registry().blocks.register_refusal("youtube", None, 0, "YouTube asks for a sign-in: fake")

        work_id = await self.run_download(["v1"], {"url": "PLabcdefghijkl"})

        self.assertEqual(self.listings, 0)
        self.assertEqual(self.downloads, [])
        self.assertEqual(await self.find_songs(), {})
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 0)
        self.assertIn("sign-in", work.last_error)

    async def test_a_song_download_downloads_the_songs_whatever_their_status_without_listing_the_video(self) -> None:
        placed_id = await self.save_placed_song("aaaaaaaaaa1")
        async with session_factory() as session:
            await SongService(session).save([{"id": placed_id, "replaygain_track_gain": Decimal("-5.20")}])
        work_id = await self.queue_song_download([placed_id])

        await get_download_worker().run_work(work_id)

        self.assertEqual(self.downloads, ["aaaaaaaaaa1"])
        self.assertEqual(self.listings, 0)
        songs = await self.find_songs()
        # Other audio: the gain it had goes, and the loudness module measures it again
        self.assertIsNone(songs["Placed"].replaygain_track_gain)
        self.assertEqual(songs["Placed"].file_status, FileStatus.PENDING)
        self.assertEqual(songs["Placed"].file, "temp://aaaaaaaaaa1.opus")
        self.assertEqual(await self.find_downloaded_ids(work_id), [placed_id])

    async def test_a_song_without_a_video_is_not_downloaded(self) -> None:
        item = {
            "title": "No video",
            "origin": SongOrigin.UPLOAD,
            "file_status": FileStatus.REQUESTED,
            "info_status": InfoStatus.TAGGED,
        }
        async with session_factory() as session:
            songs = await SongService(session).save([item])
            context = ModuleContext(session, SETTINGS, {"youtube": None}, TEMP_DIR)
            downloaded = []
            async for song, is_downloaded in self.module.download_songs([songs[0].id], context):
                downloaded.append(song)

        self.assertEqual(downloaded, [])
        self.assertEqual(self.downloads, [])

    async def test_a_song_that_fails_does_not_stop_the_other_songs_of_the_pack(self) -> None:
        first_id = await self.save_placed_song("aaaaaaaaaa3", "Breaks once")
        second_id = await self.save_placed_song("aaaaaaaaaa1", "Fine")
        self.broken_ids.add("aaaaaaaaaa3")
        work_id = await self.queue_song_download([first_id, second_id])

        await get_download_worker().run_work(work_id)

        self.assertEqual(self.downloads, ["aaaaaaaaaa3", "aaaaaaaaaa1"])
        songs = await self.find_songs()
        self.assertEqual(songs["Fine"].file_status, FileStatus.PENDING)
        self.assertEqual(songs["Breaks once"].file_status, FileStatus.ALTERED)
        self.assertIn("fake", songs["Breaks once"].module_comments["youtube"])
        work = await self.find_work(work_id)
        self.assertIn("fake", work.result["failed"][str(first_id)])
        self.assertEqual(work.result["downloaded_ids"], [second_id])

    async def test_a_song_sent_to_the_trash_while_the_pack_runs_is_not_downloaded(self) -> None:
        first_id = await self.save_placed_song("aaaaaaaaaa1", "First")
        second_id = await self.save_placed_song("aaaaaaaaaa2", "Second")
        self.deleted_on_download = (second_id, True)
        work_id = await self.queue_song_download([first_id, second_id])

        with self.assertLogs("ov_radio", level="ERROR"):
            await get_download_worker().run_work(work_id)

        self.assertEqual(self.downloads, ["aaaaaaaaaa1"])
        self.assertEqual(await self.find_downloaded_ids(work_id), [first_id])

    async def test_a_song_deleted_while_it_is_downloaded_does_not_stop_the_pack(self) -> None:
        first_id = await self.save_placed_song("aaaaaaaaaa1", "First")
        second_id = await self.save_placed_song("aaaaaaaaaa2", "Second")
        self.deleted_on_download = (first_id, False)
        work_id = await self.queue_song_download([first_id, second_id])

        with self.assertLogs("ov_radio", level="ERROR"):
            await get_download_worker().run_work(work_id)

        self.assertEqual(self.downloads, ["aaaaaaaaaa1", "aaaaaaaaaa2"])
        songs = await self.find_songs()
        self.assertEqual(songs["Second"].file_status, FileStatus.PENDING)
        self.assertEqual(await self.find_downloaded_ids(work_id), [second_id])

    async def test_a_song_download_refused_by_youtube_keeps_the_old_file_and_its_status(self) -> None:
        song_id = await self.save_placed_song("aaaaaaaaaa7")
        work_id = await self.queue_song_download([song_id])

        await get_download_worker().run_work(work_id)

        songs = await self.find_songs()
        self.assertEqual(songs["Placed"].file, "local://Artist/Placed.opus")
        self.assertEqual(songs["Placed"].file_status, FileStatus.ALTERED)
        self.assertIn("sign-in", songs["Placed"].module_comments["youtube"])
        work = await self.find_work(work_id)
        self.assertEqual(work.attempts, 0)
        self.assertIsNotNone(get_module_registry().blocks.find_block("youtube", None))

    async def save_placed_song(self, video_id: str, title: str = "Placed") -> int:
        external_id = {
            "provider": "youtube.com",
            "key_type": "id",
            "source": "youtube",
            "external_id": video_id,
        }
        item = {
            "title": title,
            "origin": SongOrigin.UPLOAD,
            "file": "local://Artist/Placed.opus",
            "file_status": FileStatus.PLACED,
            "info_status": InfoStatus.TAGGED,
            "external_ids": [external_id],
        }
        async with session_factory() as session:
            songs = await SongService(session).save([item])
        return songs[0].id

    async def queue_song_download(self, song_ids: list[int]) -> int:
        item = {
            "type": WorkType.SONG_DOWNLOAD,
            "payload": {
                "song_ids": song_ids,
                "account_user_id": None,
            },
            "run_at": utc_now(),
        }
        async with session_factory() as session:
            works = await WorkService(session).save([item])
        return works[0].id

    async def test_a_ref_that_is_not_of_youtube_is_left_to_the_other_modules(self) -> None:
        source = {
            "type": "youtube.com",
            "ref": {
                "link": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            },
            "options": {},
        }
        self.assertIs(await self.module.download_source(source, SongOrigin.SINGLE_DOWNLOAD, CALL, None), False)

    async def test_other_site_drops_the_work_at_once(self) -> None:
        # A ref the module cannot read is not tried again
        with self.assertLogs("ov_radio.workers", level="ERROR") as logs:
            work_id = await self.run_download([], {"url": "https://vimeo.com/123"})
        work = await self.find_work(work_id)
        self.assertIsNone(work.run_at)
        self.assertIn("Not a YouTube video or playlist", work.last_error)
        self.assertIsNotNone(work.ended_at)
        self.assertIn("failed for good after 1 attempts: Not a YouTube video or playlist", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
