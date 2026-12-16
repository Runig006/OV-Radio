import asyncio
import hashlib
import json
import os
import io
import shutil
import socket
import sys
import tarfile
import tempfile
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

import httpx

from ov_radio.memory_models.sync_job import SyncJob
from ov_radio.models.song import FileStatus, SongOrigin
from ov_radio.modules.base.loader import load_module
from ov_radio.modules.base.registry import ModuleRegistry
from ov_radio.modules.base.context import ModuleContext, make_platform_tag
from ov_radio.modules.base.authentication_error import AuthenticationError
from ov_radio.modules.base.not_found_error import NotFoundError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.modules.base.temporary_error import TemporaryError
from ov_radio.modules.base.http_client import ModuleHttpClient
from ov_radio.services.song_intake import SongIntake
from ov_radio.workers.sync_queue import SyncQueue
from ov_radio.workers.sync_worker import SyncWorker
from tests.sync_support import SyncDatabaseCase

PLUGIN_DIR = Path("plugins/youtube_downloader")
FAKE_YTDLP = Path("tests/fixtures/youtube/fake_ytdlp.py").resolve()
FAKE_DENO = Path("tests/fixtures/youtube/fake_deno.py").resolve()

SETTINGS = {
    "timeout_seconds": 30,
    "cookies": None,
    "update_interval_hours": 24,
    "js_runtime_enabled": False,
    "pot_provider": "none",
    "pot_provider_url": None,
    "pot_local_port": 4416,
}

COOKIES_TEXT = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tSECRET-COOKIE-VALUE\n"

POT_SERVER_URL_PART = "bgutil-ytdlp-pot-provider/archive/refs/tags/2.0.2.tar.gz"
DENO_URL = "https://github.com/denoland/deno/releases/latest/download/"
POT_PLUGIN_URL = "https://github.com/Brainicism/bgutil-ytdlp-pot-provider/releases/latest/download/bgutil-ytdlp-pot-provider.zip"
DENO_MEMBER = "deno.exe" if sys.platform == "win32" else "deno"
DENO_NAME = "deno.exe" if sys.platform == "win32" else "deno"
POT_PROVIDER_URL = "http://127.0.0.1:4416"

RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
BINARY_NAME = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
SECONDS_PER_HOUR = 3600

TRACK_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
TRACK_REF = {"video_id": "jNQXAC9IVRw"}


class BrokenStream(httpx.AsyncByteStream):
    # A body that starts and then the connection drops
    async def __aiter__(self):
        yield b"partial"
        raise httpx.ReadError("connection dropped")


class YoutubeCase(unittest.IsolatedAsyncioTestCase):
    # The real plugin folder copied to a temporary one, with a fake yt-dlp in its bin/<platform_tag>/; GitHub is a mock

    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

        # Plugin copy without the real bin/ that may be there
        self.plugin_dir = self.root / "youtube_downloader"
        shutil.copytree(PLUGIN_DIR, self.plugin_dir, ignore=shutil.ignore_patterns("bin", "__pycache__"))
        self.bin_dir = self.plugin_dir / "bin"
        self.tag_dir = self.bin_dir / make_platform_tag()

        # What the mock of GitHub answers, and what it was asked
        self.download_requests: list[httpx.Request] = []
        self.download_status = 200
        self.download_body = b"FAKE-YTDLP-BINARY"
        self.download_delay = 0.0
        self.download_broken = False

        # Bodies by a part of the URL, for what is not the yt-dlp binary: the deno zip, the bgutil plugin
        self.download_bodies: dict[str, bytes] = {}

        # The fake runs through a .cmd, which is how a Windows binary of the module's bin/ is found without an .exe
        self.log_path = self.root / "calls.log"
        self.target_dir = self.root / "downloads"
        self.target_dir.mkdir()
        environment = mock.patch.dict(os.environ, {"FAKE_YTDLP_LOG": str(self.log_path)})
        environment.start()
        self.addCleanup(environment.stop)

        # The work folder of the module is a scratch one
        self.work_root = self.root / "work"
        self.cookies_path = self.work_root / "youtube" / "cookies.txt"
        self.registry = ModuleRegistry()
        self.module = self.load_with_mock(make_platform_tag(), self.registry)

    def make_deno_zip(self) -> bytes:
        # A zip like the official ones: the binary at its root
        zip_path = self.root / "deno.zip"
        with zipfile.ZipFile(zip_path, "w") as zip_file:
            zip_file.writestr(DENO_MEMBER, "FAKE-DENO-BINARY")
        return zip_path.read_bytes()

    async def handle_download(self, request: httpx.Request) -> httpx.Response:
        self.download_requests.append(request)
        await asyncio.sleep(self.download_delay)
        if self.download_broken:
            return httpx.Response(200, stream=BrokenStream())
        body = self.download_body
        for url_part, url_body in self.download_bodies.items():
            if url_part in str(request.url):
                body = url_body
        return httpx.Response(self.download_status, content=body)

    def load_with_mock(self, platform_tag: str, registry: ModuleRegistry | None = None):
        # The module talks to the mock, never to the network
        if registry is None:
            registry = ModuleRegistry()
        with mock.patch("ov_radio.config.get_settings", return_value=mock.Mock(work_dir=str(self.work_root))):
            module = load_module(self.plugin_dir, platform_tag, registry)
        module.context.http.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle_download), follow_redirects=True)
        self.addAsyncCleanup(module.context.http.aclose)
        return module

    def install_fake_binary(self, name: str, script: Path, directory: Path | None = None) -> None:
        # bin/<platform_tag>/ unless another folder is given
        if directory is None:
            directory = self.tag_dir
        directory.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            (directory / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        else:
            launcher = directory / name
            launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)

    def write_last_update(self, hours_ago: float) -> None:
        self.tag_dir.mkdir(parents=True, exist_ok=True)
        (self.tag_dir / ".last_update").write_text(str(time.time() - hours_ago * SECONDS_PER_HOUR), encoding="utf-8")

    def use_mode(self, mode: str) -> None:
        # A fake that was just updated, so no call of the test starts with -U
        self.install_fake_binary("yt-dlp", FAKE_YTDLP)
        self.write_last_update(0)
        patcher = mock.patch.dict(os.environ, {"FAKE_YTDLP_MODE": mode})
        patcher.start()
        self.addCleanup(patcher.stop)

    async def resolve(self, ref: dict, settings: dict) -> list:
        # The entries yt-dlp lists for a ref
        return await self.module.instance.downloader.tracks.list_entries(ref, settings)

    def read_calls(self) -> list[list[str]]:
        calls = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            calls.append(json.loads(line))
        return calls


class TestYoutubeLoading(YoutubeCase):
    async def test_real_plugin_loads_with_its_manifest_and_translations(self) -> None:
        self.assertEqual(self.module.state, "loaded", self.module.error)
        manifest = self.module.manifest
        self.assertEqual(manifest.name, "youtube_downloader")
        self.assertEqual(manifest.entry, "youtube_module:YouTubeModule")
        settings = {}
        for setting in manifest.settings:
            settings[setting.key] = setting
        self.assertEqual(settings["timeout_seconds"].default, 900)
        self.assertEqual(settings["timeout_seconds"].minimum, 30)
        self.assertIsNone(settings["cookies"].default)
        self.assertTrue(settings["cookies"].secret)
        self.assertNotIn("cookies_file", settings)
        self.assertNotIn("po_token", settings)
        self.assertNotIn("audio_format", settings)
        self.assertEqual(settings["update_interval_hours"].default, 24)
        self.assertEqual(settings["update_interval_hours"].minimum, 1)
        self.assertIs(settings["js_runtime_enabled"].default, True)
        self.assertEqual(settings["pot_provider"].default, "none")
        self.assertEqual(settings["pot_provider"].choices, ["none", "local", "external"])
        self.assertFalse(settings["pot_provider_url"].secret)
        self.assertIsNone(settings["pot_provider_url"].default)
        self.assertEqual(settings["pot_local_port"].default, 4416)

        # Every setting has label and help in both languages, and so has the module
        for language in ("en", "es"):
            translations = self.module.translations[language]
            self.assertIn("module.name", translations)
            self.assertIn("module.description", translations)
            for key in settings:
                self.assertIn(f"settings.{key}.label", translations)
                self.assertIn(f"settings.{key}.help", translations)

    async def test_registers_its_downloader_by_type(self) -> None:
        downloader = self.module.instance.downloader
        self.assertEqual(downloader.TYPE, "youtube")
        self.assertEqual(downloader.OPTIONS, [])
        self.assertEqual(self.registry.list_module_downloaders("youtube_downloader"), [downloader])
        self.assertEqual(self.registry.find_downloader("youtube")[1], downloader)
        self.assertEqual(self.registry.providers_by_module, {})


class TestYoutubeResolve(YoutubeCase):
    async def test_playlist_marks_unavailable_entries(self) -> None:
        self.use_mode("playlist")
        entries = await self.resolve({"playlist_id": "PL1"}, SETTINGS)

        # Private and deleted entries are listed but not available
        self.assertEqual(len(entries), 4)
        availability = []
        for entry in entries:
            availability.append(entry.available)
        self.assertEqual(availability, [True, False, True, False])
        self.assertEqual(entries[0].key, "aaaaaaaaaaa")
        self.assertEqual(entries[0].ref, {"video_id": "aaaaaaaaaaa"})
        self.assertEqual(entries[0].info.raw, "Camilo - Luna (Official Video)")
        self.assertEqual(entries[0].info.trust, "raw")
        self.assertIsNone(entries[0].info.title)
        self.assertEqual(entries[0].info.artists, [])
        self.assertEqual(entries[0].info.duration, 215)
        self.assertEqual(entries[1].key, "bbbbbbbbbbb")
        self.assertEqual(entries[2].key, "ccccccccccc")
        self.assertEqual(entries[2].info.duration, 3601)

    async def test_the_flags_of_the_call(self) -> None:
        self.use_mode("playlist")
        await self.resolve({"playlist_id": "PL1"}, SETTINGS)

        self.assertEqual(
            self.read_calls(),
            [["--dump-json", "--flat-playlist", "--no-warnings", "--ignore-config", "https://www.youtube.com/playlist?list=PL1"]],
        )

    async def test_video_with_youtube_music_metadata(self) -> None:
        self.use_mode("video")
        entries = await self.resolve({"video_id": "jNQXAC9IVRw"}, SETTINGS)

        # Track and artist of YouTube Music are read out of the video, the title stays as raw
        self.assertEqual(len(entries), 1)
        info = entries[0].info
        self.assertEqual(info.trust, "parsed")
        self.assertEqual(info.title, "Zoo Song")
        self.assertEqual(info.raw, "Me at the zoo")
        self.assertEqual((info.artists[0].name, info.artists[0].role, info.artists[0].is_primary), ("The Elephants", "main", True))
        self.assertEqual((info.album.name, info.album.year), ("At the Zoo", 2005))
        self.assertEqual(info.duration, 19)

    async def test_a_playlist_that_does_not_exist_is_not_found(self) -> None:
        self.use_mode("missing_playlist")
        with self.assertRaises(NotFoundError) as context:
            await self.resolve({"playlist_id": "PLabcdefghijk"}, SETTINGS)
        self.assertIn("does not exist", str(context.exception))

    async def test_unavailable_video_is_not_found(self) -> None:
        self.use_mode("unavailable")
        with self.assertRaises(NotFoundError) as context:
            await self.resolve({"video_id": "aaaaaaaaaaa"}, SETTINGS)
        self.assertIn("Video unavailable", str(context.exception))

    async def test_other_failure_is_temporary_with_the_stderr(self) -> None:
        self.use_mode("failure")
        with self.assertRaises(TemporaryError) as context:
            await self.resolve({"video_id": "aaaaaaaaaaa"}, SETTINGS)
        self.assertIn("HTTP Error 429", str(context.exception))

    async def test_output_that_is_not_json(self) -> None:
        self.use_mode("garbage")
        with self.assertRaises(PermanentError) as context:
            await self.resolve({"video_id": "aaaaaaaaaaa"}, SETTINGS)
        self.assertIn("this is not json", str(context.exception))

    async def test_timeout_kills_the_process(self) -> None:
        self.use_mode("sleep")
        settings = dict(SETTINGS)
        settings["timeout_seconds"] = 0.5
        with self.assertRaises(TemporaryError):
            await self.resolve({"video_id": "aaaaaaaaaaa"}, settings)


class TestYoutubeRefs(YoutubeCase):
    async def test_a_video_ref_gives_the_watch_url_and_a_playlist_ref_the_playlist_url(self) -> None:
        self.use_mode("video")
        await self.resolve({"video_id": "jNQXAC9IVRw"}, SETTINGS)
        await self.resolve({"playlist_id": "PLabcdefghijk"}, SETTINGS)

        calls = self.read_calls()
        self.assertEqual(calls[0][-1], TRACK_URL)
        self.assertEqual(calls[1][-1], "https://www.youtube.com/playlist?list=PLabcdefghijk")

    async def test_a_ref_without_ids_is_permanent(self) -> None:
        self.use_mode("video")
        with self.assertRaises(PermanentError) as context:
            await self.resolve({"nothing": "here"}, SETTINGS)
        self.assertIn("video_id", str(context.exception))

    async def test_listed_entries_carry_key_and_ref(self) -> None:
        self.use_mode("video")
        entries = await self.resolve({"video_id": "jNQXAC9IVRw"}, SETTINGS)

        self.assertEqual(entries[0].key, "jNQXAC9IVRw")
        self.assertEqual(entries[0].ref, {"video_id": "jNQXAC9IVRw"})


class TestYoutubeParse(YoutubeCase):
    def parse(self, text: str):
        return self.module.instance.downloader.parse(text)

    async def test_urls_of_a_video(self) -> None:
        for url in (
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "http://youtube.com/watch?v=jNQXAC9IVRw&t=10s",
            "https://m.youtube.com/watch?v=jNQXAC9IVRw",
            "https://youtu.be/jNQXAC9IVRw",
            "https://youtu.be/jNQXAC9IVRw?si=abc",
            "https://music.youtube.com/watch?v=jNQXAC9IVRw&list=RDAMVMjNQXAC9IVRw",
            "https://www.youtube.com/shorts/jNQXAC9IVRw",
            "youtube.com/watch?v=jNQXAC9IVRw",
            "  https://youtu.be/jNQXAC9IVRw  ",
        ):
            self.assertEqual(self.parse(url), {"video_id": "jNQXAC9IVRw"}, url)

    async def test_urls_of_a_playlist(self) -> None:
        for url in (
            "https://www.youtube.com/playlist?list=PLabcdefghijklmnop",
            "https://music.youtube.com/playlist?list=OLAK5uy_nabcdefghijklmnopqrstuvwxyz1",
        ):
            ref = self.parse(url)
            self.assertEqual(list(ref.keys()), ["playlist_id"], url)
            self.assertEqual(ref["playlist_id"], url.split("list=")[1])

    async def test_bare_ids(self) -> None:
        self.assertEqual(self.parse("jNQXAC9IVRw"), {"video_id": "jNQXAC9IVRw"})
        self.assertEqual(self.parse("K-H44SrDPfY"), {"video_id": "K-H44SrDPfY"})
        self.assertEqual(self.parse("_-_-_-_-_-_"), {"video_id": "_-_-_-_-_-_"})
        self.assertEqual(self.parse("PLabcdefghijklmnop"), {"playlist_id": "PLabcdefghijklmnop"})
        self.assertEqual(self.parse("OLAK5uy_nabcdefghijklmnopqrstuvwxyz1"), {"playlist_id": "OLAK5uy_nabcdefghijklmnopqrstuvwxyz1"})

    async def test_garbage_is_none(self) -> None:
        for text in (
            "",
            "   ",
            "hello",
            "jNQXAC9IVR",
            "jNQXAC9IVRwx",
            "not a url at all",
            "https://example.com/watch?v=jNQXAC9IVRw",
            "https://vimeo.com/123",
            "https://www.youtube.com/@channel",
            "https://www.youtube.com/watch",
            "https://www.youtube.com/watch?v=short",
            "https://www.youtube.com/playlist?list=PL1",
            "https://www.youtube.com/playlist",
            "https://www.youtube.com/shorts/",
            "https://youtu.be/",
            "https://youtu.be/jNQXAC9IVRw/extra",
        ):
            self.assertIsNone(self.parse(text), repr(text))


class TestYoutubeSearch(YoutubeCase):
    async def test_search_uses_ytsearch(self) -> None:
        self.use_mode("playlist")
        results = await self.module.instance.downloader.search("camilo luna", 7, SETTINGS)

        # The unavailable entries of the listing are not results
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].ref, {"video_id": "aaaaaaaaaaa"})
        self.assertEqual(results[0].info.raw, "Camilo - Luna (Official Video)")
        self.assertEqual(results[1].ref, {"video_id": "ccccccccccc"})
        self.assertEqual(
            self.read_calls(),
            [["--dump-json", "--flat-playlist", "--no-warnings", "--ignore-config", "ytsearch7:camilo luna"]],
        )


class TestYoutubeFetch(YoutubeCase):
    async def test_fetch_returns_the_printed_path(self) -> None:
        self.use_mode("fetch")
        path = await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)

        self.assertEqual(path.resolve(), (self.target_dir / "jNQXAC9IVRw.webm").resolve())
        self.assertEqual(path.read_bytes(), b"audio")
        self.assertEqual(
            self.read_calls(),
            [[
                "-f", "bestaudio", "--no-playlist", "--ignore-config", "--no-warnings",
                "-o", f"{self.target_dir.as_posix()}/%(id)s.%(ext)s", "--print", "after_move:filepath",
                "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            ]],
        )

    async def test_cookies_come_from_the_settings(self) -> None:
        self.use_mode("fetch")
        settings = dict(SETTINGS)
        settings["cookies"] = COOKIES_TEXT
        await self.module.instance.downloader.download(TRACK_REF, self.target_dir, settings)

        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--cookies") + 1], str(self.cookies_path))

    async def test_the_audio_is_downloaded_as_it_is_without_conversion_or_ffmpeg(self) -> None:
        self.use_mode("fetch")
        self.install_fake_binary("ffmpeg", FAKE_YTDLP, self.bin_dir)
        await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)

        arguments = self.read_calls()[0]
        self.assertNotIn("-x", arguments)
        self.assertNotIn("--audio-format", arguments)
        self.assertNotIn("--ffmpeg-location", arguments)
        self.assertNotIn("--cookies", arguments)

    async def test_printed_file_that_does_not_exist(self) -> None:
        self.use_mode("fetch_missing")
        with self.assertRaises(PermanentError) as context:
            await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)
        self.assertIn("does not exist", str(context.exception))

    async def test_unavailable_video_is_not_found(self) -> None:
        self.use_mode("unavailable")
        with self.assertRaises(NotFoundError):
            await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)

    async def test_failure_is_temporary(self) -> None:
        self.use_mode("failure")
        with self.assertRaises(TemporaryError):
            await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)


class TestYoutubeHealth(YoutubeCase):
    async def test_health_with_the_binary(self) -> None:
        self.use_mode("video")
        health = await self.module.instance.health(SETTINGS)

        self.assertTrue(health.ok)
        self.assertEqual(health.version, "2099.01.01")
        self.assertEqual(health.message, "yt-dlp 2099.01.01; deno disabled; cookies: no, pot_provider: none")

    async def test_health_when_the_binary_fails(self) -> None:
        self.use_mode("version_fails")
        health = await self.module.instance.health(SETTINGS)

        self.assertFalse(health.ok)
        self.assertIn("version exploded", health.message)


class TestYoutubeCookies(YoutubeCase):
    def with_cookies(self, content: str | None = COOKIES_TEXT) -> dict:
        settings = dict(SETTINGS)
        settings["cookies"] = content
        return settings

    async def test_resolve_passes_the_cookies_file(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, self.with_cookies())

        self.assertEqual(
            self.read_calls(),
            [["--dump-json", "--flat-playlist", "--no-warnings", "--ignore-config", "--cookies", str(self.cookies_path), TRACK_URL]],
        )
        self.assertEqual(self.cookies_path.read_text(encoding="utf-8"), COOKIES_TEXT)

    async def test_search_passes_the_cookies(self) -> None:
        self.use_mode("playlist")
        await self.module.instance.downloader.search("camilo luna", 3, self.with_cookies())

        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--cookies") + 1], str(self.cookies_path))
        self.assertEqual(arguments[-1], "ytsearch3:camilo luna")

    async def test_fetch_passes_the_cookies(self) -> None:
        self.use_mode("fetch")
        await self.module.instance.downloader.download(TRACK_REF, self.target_dir, self.with_cookies())

        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--cookies") + 1], str(self.cookies_path))

    async def test_no_cookies_when_the_setting_is_empty(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, SETTINGS)
        await self.module.instance.downloader.search("x", 1, SETTINGS)

        for arguments in self.read_calls():
            self.assertNotIn("--cookies", arguments)
        self.assertFalse(self.cookies_path.exists())

    async def test_the_file_is_written_only_when_the_setting_changed(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, self.with_cookies())
        hash_path = self.cookies_path.with_name("cookies.txt.sha256")
        self.assertEqual(hash_path.read_text(encoding="utf-8"), hashlib.sha256(COOKIES_TEXT.encode("utf-8")).hexdigest())

        # The same setting leaves the file alone, even a file that someone touched
        self.cookies_path.write_text("EDITED BY HAND", encoding="utf-8")
        stamp = self.cookies_path.stat().st_mtime_ns
        await self.resolve(TRACK_REF, self.with_cookies())
        self.assertEqual(self.cookies_path.read_text(encoding="utf-8"), "EDITED BY HAND")
        self.assertEqual(self.cookies_path.stat().st_mtime_ns, stamp)

        # Another content is written
        other = COOKIES_TEXT + ".youtube.com\tTRUE\t/\tTRUE\t2000000000\tHSID\tOTHER\n"
        await self.resolve(TRACK_REF, self.with_cookies(other))
        self.assertEqual(self.cookies_path.read_text(encoding="utf-8"), other)
        self.assertEqual(hash_path.read_text(encoding="utf-8"), hashlib.sha256(other.encode("utf-8")).hexdigest())

    async def test_a_deleted_file_is_written_again(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, self.with_cookies())
        self.cookies_path.unlink()
        await self.resolve(TRACK_REF, self.with_cookies())
        self.assertEqual(self.cookies_path.read_text(encoding="utf-8"), COOKIES_TEXT)

    async def test_an_empty_setting_removes_the_file(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, self.with_cookies())
        self.assertTrue(self.cookies_path.is_file())

        for empty in (None, "", "  \n"):
            await self.resolve(TRACK_REF, self.with_cookies(COOKIES_TEXT))
            await self.resolve(TRACK_REF, self.with_cookies(empty))
            self.assertFalse(self.cookies_path.exists())
            self.assertFalse(self.cookies_path.with_name("cookies.txt.sha256").exists())
            self.assertNotIn("--cookies", self.read_calls()[-1])

    async def test_line_endings_of_a_paste_are_normalized(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, self.with_cookies("# Netscape HTTP Cookie File\r\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tx"))
        self.assertEqual(self.cookies_path.read_bytes(), b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tx\n")

    async def test_the_content_never_reaches_the_logs_or_the_health(self) -> None:
        self.use_mode("video")
        with self.assertLogs("ov_radio.modules.youtube_downloader", level="INFO") as logs:
            await self.resolve(TRACK_REF, self.with_cookies())
            await self.resolve(TRACK_REF, self.with_cookies(None))
        for line in logs.output:
            self.assertNotIn("SECRET-COOKIE-VALUE", line)
        self.assertIn("Cookies written", "\n".join(logs.output))

        health = await self.module.instance.health(self.with_cookies())
        self.assertIn("cookies: yes", health.message)
        self.assertNotIn("SECRET-COOKIE-VALUE", health.message)


class TestYoutubeSignIn(YoutubeCase):
    async def test_sign_in_request_is_an_authentication_error(self) -> None:
        self.use_mode("sign_in")
        with self.assertRaises(AuthenticationError) as context:
            await self.resolve(TRACK_REF, SETTINGS)

        # It is permanent, so nothing retries it, and it says what is missing
        self.assertIsInstance(context.exception, PermanentError)
        self.assertIn("PO token provider", str(context.exception))
        self.assertIn("Sign in to confirm", str(context.exception))

    async def test_search_and_fetch_map_it_too(self) -> None:
        self.use_mode("sign_in")
        with self.assertRaises(AuthenticationError):
            await self.module.instance.downloader.search("x", 1, SETTINGS)
        with self.assertRaises(AuthenticationError):
            await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)


class TestYoutubeExternalPotProvider(YoutubeCase):
    def external_settings(self) -> dict:
        settings = dict(SETTINGS)
        settings["pot_provider"] = "external"
        settings["pot_provider_url"] = POT_PROVIDER_URL
        return settings

    async def test_plugin_dir_and_extractor_args(self) -> None:
        self.use_mode("video")
        self.download_bodies[POT_PLUGIN_URL] = b"FAKE-PLUGIN-ZIP"
        await self.resolve(TRACK_REF, self.external_settings())

        # The plugin zip sits in its own folder of bin/, and yt-dlp is told that folder and the server
        plugin_dir = self.bin_dir / "yt-dlp-plugins"
        self.assertEqual((plugin_dir / "bgutil-ytdlp-pot-provider.zip").read_bytes(), b"FAKE-PLUGIN-ZIP")
        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--plugin-dirs") + 1], str(plugin_dir))
        self.assertEqual(arguments[arguments.index("--extractor-args") + 1], f"youtubepot-bgutilhttp:base_url={POT_PROVIDER_URL}")
        self.assertEqual(arguments.count("--extractor-args"), 1)

        # Only the plugin is in the folder, no temporary file
        names = []
        for child in plugin_dir.iterdir():
            names.append(child.name)
        self.assertEqual(names, ["bgutil-ytdlp-pot-provider.zip"])

    async def test_there_is_no_manual_po_token_any_more(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, SETTINGS)
        arguments = self.read_calls()[0]
        self.assertNotIn("--extractor-args", arguments)
        self.assertNotIn("--plugin-dirs", arguments)

    async def test_plugin_is_downloaded_once(self) -> None:
        self.use_mode("video")
        self.download_bodies[POT_PLUGIN_URL] = b"FAKE-PLUGIN-ZIP"
        settings = self.external_settings()
        await self.resolve(TRACK_REF, settings)
        await self.module.instance.downloader.search("x", 1, settings)

        plugin_requests = []
        for request in self.download_requests:
            if str(request.url) == POT_PLUGIN_URL:
                plugin_requests.append(request)
        self.assertEqual(len(plugin_requests), 1)

    async def test_without_a_provider_the_plugin_is_not_downloaded(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, SETTINGS)

        self.assertEqual(self.download_requests, [])
        self.assertFalse((self.bin_dir / "yt-dlp-plugins").exists())

    async def test_a_url_without_the_external_provider_is_ignored(self) -> None:
        self.use_mode("video")
        settings = dict(SETTINGS)
        settings["pot_provider_url"] = POT_PROVIDER_URL
        await self.resolve(TRACK_REF, settings)

        self.assertNotIn("--extractor-args", self.read_calls()[0])
        self.assertEqual(self.download_requests, [])

    async def test_external_without_a_url_warns_and_uses_no_provider(self) -> None:
        self.use_mode("video")
        settings = self.external_settings()
        settings["pot_provider_url"] = None
        with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
            await self.resolve(TRACK_REF, settings)

        self.assertIn("pot_provider_url is empty", logs.output[0])
        self.assertNotIn("--extractor-args", self.read_calls()[0])

    async def test_failed_plugin_download_is_raised_and_leaves_nothing(self) -> None:
        self.use_mode("video")
        self.download_status = 503
        with self.assertRaises(TemporaryError):
            await self.resolve(TRACK_REF, self.external_settings())

        self.assertEqual(list((self.bin_dir / "yt-dlp-plugins").iterdir()), [])


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def make_pot_server_archive() -> bytes:
    # Like a GitHub source archive: one top-level folder with the server/ of the project and other things that are not kept
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar_file:
        files = {
            "bgutil-ytdlp-pot-provider-2.0.2/README.md": b"readme",
            "bgutil-ytdlp-pot-provider-2.0.2/plugin/yt_dlp_plugins/x.py": b"plugin",
            "bgutil-ytdlp-pot-provider-2.0.2/server/package.json": b"{}",
            "bgutil-ytdlp-pot-provider-2.0.2/server/src/main.ts": b"// main",
        }
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar_file.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class TestYoutubeLocalPotServer(YoutubeCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.port = find_free_port()
        self.deno_log = self.root / "deno.log"
        self.pot_server = self.module.instance.pot_server
        environment = mock.patch.dict(os.environ, {"FAKE_DENO_LOG": str(self.deno_log)})
        environment.start()
        self.addCleanup(environment.stop)

        # What GitHub answers for the server source, and a deno that plays the server; the module is stopped whatever the test did
        self.download_bodies[POT_SERVER_URL_PART] = make_pot_server_archive()
        self.download_bodies[POT_PLUGIN_URL] = b"FAKE-PLUGIN-ZIP"
        self.install_fake_binary("deno", FAKE_DENO)
        self.use_mode("video")
        self.addAsyncCleanup(self.module.instance.stop)
        self.server_dir = self.bin_dir / "bgutil_pot_server" / "server"

    def local_settings(self, port: int | None = None) -> dict:
        settings = dict(SETTINGS)
        settings["pot_provider"] = "local"
        settings["pot_local_port"] = port or self.port
        return settings

    def read_deno_calls(self) -> list[dict]:
        calls = []
        if not self.deno_log.exists():
            return calls
        for line in self.deno_log.read_text(encoding="utf-8").splitlines():
            calls.append(json.loads(line))
        return calls

    def read_run_calls(self) -> list[dict]:
        calls = []
        for call in self.read_deno_calls():
            if call["arguments"][0] == "run":
                calls.append(call)
        return calls

    async def answers(self, port: int | None = None) -> bool:
        return await self.pot_server.ping(port or self.port)

    async def test_the_first_call_starts_the_server_and_points_yt_dlp_to_it(self) -> None:
        await self.resolve(TRACK_REF, self.local_settings())

        # The source was unpacked without the top folder and without what is not server/
        self.assertEqual((self.server_dir / "src" / "main.ts").read_text(encoding="utf-8"), "// main")
        self.assertFalse((self.bin_dir / "bgutil_pot_server" / "plugin").exists())
        self.assertFalse((self.bin_dir / "bgutil_pot_server" / "README.md").exists())

        # Packages installed once in server/, then the server run from server/node_modules on the local address
        calls = self.read_deno_calls()
        self.assertEqual(calls[0]["arguments"], ["install", "--allow-scripts=npm:canvas", "--frozen"])
        self.assertEqual(Path(calls[0]["cwd"]).resolve(), self.server_dir.resolve())
        self.assertEqual(
            calls[1]["arguments"],
            ["run", "--allow-env", "--allow-net", "--allow-ffi=.", "--allow-read=.", "../src/main.ts", "--port", str(self.port), "--host", "127.0.0.1"],
        )
        self.assertEqual(Path(calls[1]["cwd"]).resolve(), (self.server_dir / "node_modules").resolve())
        self.assertTrue(await self.answers())

        # yt-dlp is given the plugin and the local server
        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--plugin-dirs") + 1], str(self.bin_dir / "yt-dlp-plugins"))
        self.assertEqual(arguments[arguments.index("--extractor-args") + 1], f"youtubepot-bgutilhttp:base_url=http://127.0.0.1:{self.port}")

    async def test_the_server_starts_once_and_the_source_is_downloaded_once(self) -> None:
        settings = self.local_settings()
        await self.resolve(TRACK_REF, settings)
        await self.module.instance.downloader.search("x", 1, settings)
        await self.resolve(TRACK_REF, settings)

        self.assertEqual(len(self.read_run_calls()), 1)
        self.assertEqual(len(self.read_deno_calls()), 2)
        archive_requests = []
        for request in self.download_requests:
            if POT_SERVER_URL_PART in str(request.url):
                archive_requests.append(request)
        self.assertEqual(len(archive_requests), 1)
        names = []
        for child in (self.bin_dir).iterdir():
            names.append(child.name)
        self.assertEqual(sorted(names), sorted([self.tag_dir.name, "bgutil_pot_server", "yt-dlp-plugins"]))

    async def test_calls_at_the_same_time_start_one_server(self) -> None:
        settings = self.local_settings()
        await asyncio.gather(self.resolve(TRACK_REF, settings), self.resolve(TRACK_REF, settings), self.resolve(TRACK_REF, settings))
        self.assertEqual(len(self.read_run_calls()), 1)

    async def test_nothing_starts_until_a_call_needs_it(self) -> None:
        await self.resolve(TRACK_REF, SETTINGS)
        self.assertEqual(self.read_deno_calls(), [])
        self.assertFalse(self.pot_server.is_running())
        self.assertFalse(await self.answers())

    async def test_stop_ends_the_server_and_its_port_is_free(self) -> None:
        await self.resolve(TRACK_REF, self.local_settings())
        self.assertTrue(self.pot_server.is_running())
        await self.module.instance.stop()

        self.assertFalse(self.pot_server.is_running())
        self.assertFalse(await self.answers())
        self.assertEqual(self.pot_server.readers, [])

        # Stopping again, or a module that never started its server, is fine
        await self.module.instance.stop()

    async def test_a_server_that_died_is_started_again(self) -> None:
        settings = self.local_settings()
        await self.resolve(TRACK_REF, settings)
        await self.module.context.kill_process_tree(self.pot_server.process)
        await self.pot_server.process.wait()
        self.assertFalse(await self.answers())

        with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
            await self.resolve(TRACK_REF, settings)
        self.assertIn("had exited", logs.output[0])
        self.assertEqual(len(self.read_run_calls()), 2)
        self.assertTrue(await self.answers())

    async def test_another_port_restarts_the_server_there(self) -> None:
        await self.resolve(TRACK_REF, self.local_settings())
        other_port = find_free_port()
        await self.resolve(TRACK_REF, self.local_settings(other_port))

        self.assertFalse(await self.answers())
        self.assertTrue(await self.answers(other_port))
        arguments = self.read_calls()[-1]
        self.assertEqual(arguments[arguments.index("--extractor-args") + 1], f"youtubepot-bgutilhttp:base_url=http://127.0.0.1:{other_port}")

    async def test_a_server_that_exits_is_a_temporary_error_with_what_it_said(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_DENO_MODE": "server_exits"}):
            with self.assertRaises(TemporaryError) as context:
                await self.resolve(TRACK_REF, self.local_settings())

        self.assertIn("exited with 1", str(context.exception))
        self.assertIn("Could not listen on port", str(context.exception))
        self.assertFalse(self.pot_server.is_running())
        self.assertIsNone(self.pot_server.process)

        # The next call tries again, with a deno that works
        await self.resolve(TRACK_REF, self.local_settings())
        self.assertTrue(await self.answers())

    async def test_a_server_that_never_answers_is_a_temporary_error_and_is_ended(self) -> None:
        plugin_module = sys.modules["ov_radio_plugins.youtube_downloader.ytdlp.ytdlp_pot_server"]
        with mock.patch.dict(os.environ, {"FAKE_DENO_MODE": "server_silent"}):
            with mock.patch.object(plugin_module, "START_TIMEOUT_SECONDS", 1.5):
                with self.assertRaises(TemporaryError) as context:
                    await self.resolve(TRACK_REF, self.local_settings())

        self.assertIn("did not answer", str(context.exception))
        self.assertFalse(self.pot_server.is_running())
        self.assertIsNone(self.pot_server.process)

    async def test_packages_that_cannot_be_installed_are_a_temporary_error_and_leave_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_DENO_MODE": "install_fails"}):
            with self.assertRaises(TemporaryError) as context:
                await self.resolve(TRACK_REF, self.local_settings())

        self.assertIn("could not reach the registry", str(context.exception))
        self.assertFalse((self.server_dir / "node_modules").exists())
        self.assertEqual(self.read_run_calls(), [])

    async def test_the_output_of_the_server_goes_to_the_module_log(self) -> None:
        with self.assertLogs("ov_radio.modules.youtube_downloader", level="INFO") as logs:
            await self.resolve(TRACK_REF, self.local_settings())
            await self.module.instance.stop()

        output = "\n".join(logs.output)
        self.assertIn(f"INFO:ov_radio.modules.youtube_downloader:PO token server: Started POT server (v2099) on address 127.0.0.1:{self.port}", output)
        self.assertIn("WARNING:ov_radio.modules.youtube_downloader:PO token server: a warning of the server", output)
        self.assertIn("Stopping the PO token server", output)

    async def test_the_health_says_whether_the_local_server_runs(self) -> None:
        settings = self.local_settings()
        health = await self.module.instance.health(settings)
        self.assertEqual(health.message, "yt-dlp 2099.01.01; deno disabled; cookies: no, pot_provider: local (stopped)")

        await self.resolve(TRACK_REF, settings)
        health = await self.module.instance.health(settings)
        self.assertEqual(health.message, "yt-dlp 2099.01.01; deno disabled; cookies: no, pot_provider: local (running)")


class TestManagedArchiveOfThePlugin(YoutubeCase):
    async def test_a_broken_archive_leaves_nothing_behind(self) -> None:
        self.download_bodies[POT_SERVER_URL_PART] = b"this is not a tar.gz"
        with self.assertRaises(Exception):
            await self.module.instance.binaries.pot_server.ensure()

        self.assertEqual(list(self.bin_dir.iterdir()), [])


class TestYoutubeJsRuntime(YoutubeCase):
    async def test_deno_is_downloaded_and_passed_with_the_flag(self) -> None:
        self.use_mode("video")
        self.download_bodies[DENO_URL] = self.make_deno_zip()
        settings = dict(SETTINGS)
        settings["js_runtime_enabled"] = True
        await self.resolve(TRACK_REF, settings)

        # The member of the zip is in bin/<platform_tag>/ and is what the flag points to
        deno_path = self.tag_dir / DENO_NAME
        self.assertEqual(deno_path.read_bytes(), b"FAKE-DENO-BINARY")
        arguments = self.read_calls()[0]
        self.assertEqual(arguments[arguments.index("--js-runtimes") + 1], f"deno:{deno_path}")
        self.assertEqual(len(self.download_requests), 1)
        self.assertTrue(str(self.download_requests[0].url).startswith(DENO_URL))

        # The next call does not download it again
        await self.module.instance.downloader.search("x", 1, settings)
        self.assertEqual(len(self.download_requests), 1)

    async def test_the_flag_is_on_search_and_fetch_too(self) -> None:
        self.use_mode("fetch")
        self.install_fake_binary("deno", FAKE_DENO)
        settings = dict(SETTINGS)
        settings["js_runtime_enabled"] = True
        await self.module.instance.downloader.download(TRACK_REF, self.target_dir, settings)
        self.use_mode("playlist")
        await self.module.instance.downloader.search("x", 1, settings)

        for arguments in self.read_calls():
            self.assertIn("--js-runtimes", arguments)
        self.assertEqual(self.download_requests, [])

    async def test_disabled_runtime_has_no_flag_and_no_download(self) -> None:
        self.use_mode("video")
        await self.resolve(TRACK_REF, SETTINGS)

        self.assertNotIn("--js-runtimes", self.read_calls()[0])
        self.assertEqual(self.download_requests, [])


class TestYoutubeHealthMessage(YoutubeCase):
    async def test_versions_and_what_is_configured_without_the_values(self) -> None:
        self.use_mode("video")
        self.install_fake_binary("deno", FAKE_DENO)
        settings = dict(SETTINGS)
        settings["js_runtime_enabled"] = True
        settings["cookies"] = COOKIES_TEXT
        settings["pot_provider"] = "external"
        settings["pot_provider_url"] = POT_PROVIDER_URL
        health = await self.module.instance.health(settings)

        self.assertTrue(health.ok)
        self.assertEqual(health.version, "2099.01.01")
        self.assertEqual(health.message, "yt-dlp 2099.01.01; deno 2099.2.3; cookies: yes, pot_provider: external")
        for secret in (COOKIES_TEXT, "SECRET-COOKIE-VALUE", POT_PROVIDER_URL):
            self.assertNotIn(secret, health.message)

    async def test_deno_that_fails_is_not_ok(self) -> None:
        self.use_mode("video")
        self.install_fake_binary("deno", FAKE_DENO)
        settings = dict(SETTINGS)
        settings["js_runtime_enabled"] = True
        with mock.patch.dict(os.environ, {"FAKE_DENO_MODE": "version_fails"}):
            health = await self.module.instance.health(settings)

        self.assertFalse(health.ok)
        self.assertIn("deno exploded", health.message)
        self.assertEqual(health.version, "2099.01.01")


class TestYoutubeEnsureBinary(YoutubeCase):
    async def test_missing_binary_is_downloaded(self) -> None:
        path = await self.module.instance.binaries.ensure_binary()

        self.assertEqual(path, self.tag_dir / BINARY_NAME)
        self.assertEqual(path.read_bytes(), self.download_body)
        self.assertEqual(len(self.download_requests), 1)
        self.assertEqual(str(self.download_requests[0].url), f"{RELEASE_URL}{BINARY_NAME}")

        # Nothing else is left in the folder but the timestamp of the update check
        names = []
        for child in self.tag_dir.iterdir():
            names.append(child.name)
        self.assertEqual(sorted(names), [".last_update", BINARY_NAME])
        if sys.platform != "win32":
            self.assertTrue(os.access(path, os.X_OK))

    async def test_download_marks_the_binary_as_just_updated(self) -> None:
        await self.module.instance.binaries.ensure_binary()

        self.assertFalse(self.module.instance.binaries.is_update_due(24))

    async def test_present_binary_is_not_downloaded(self) -> None:
        self.tag_dir.mkdir(parents=True)
        present = self.tag_dir / BINARY_NAME
        present.write_bytes(b"already here")
        present.chmod(0o755)

        path = await self.module.instance.binaries.ensure_binary()

        self.assertEqual(path, present)
        self.assertEqual(present.read_bytes(), b"already here")
        self.assertEqual(self.download_requests, [])

    async def test_binary_of_bin_or_path_does_not_count(self) -> None:
        # Only bin/<platform_tag>/ is the module's own copy: a yt-dlp elsewhere does not stop the download
        self.install_fake_binary("yt-dlp", FAKE_YTDLP, self.bin_dir)
        await self.module.instance.binaries.ensure_binary()

        self.assertEqual(len(self.download_requests), 1)

    async def test_concurrent_calls_download_once(self) -> None:
        self.download_delay = 0.2
        paths = await asyncio.gather(
            self.module.instance.binaries.ensure_binary(),
            self.module.instance.binaries.ensure_binary(),
            self.module.instance.binaries.ensure_binary(),
        )

        self.assertEqual(len(self.download_requests), 1)
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(paths[1], paths[2])

    async def test_assets_of_every_platform(self) -> None:
        expected = {
            "win32_amd64": "yt-dlp.exe",
            "linux_x86_64": "yt-dlp_linux",
            "linux_aarch64": "yt-dlp_linux_aarch64",
            "darwin_arm64": "yt-dlp_macos",
            "darwin_x86_64": "yt-dlp_macos",
        }
        for platform_tag, asset in expected.items():
            with self.subTest(platform_tag=platform_tag):
                self.download_requests.clear()
                module = self.load_with_mock(platform_tag)
                await module.instance.binaries.ensure_binary()

                self.assertEqual(str(self.download_requests[0].url), f"{RELEASE_URL}{asset}")
                self.assertTrue((self.bin_dir / platform_tag).is_dir())

    async def test_unknown_platform_is_permanent(self) -> None:
        module = self.load_with_mock("plan9_mips")
        with self.assertRaises(PermanentError) as context:
            await module.instance.binaries.ensure_binary()

        self.assertEqual(str(context.exception), "no yt-dlp build for plan9_mips")
        self.assertEqual(self.download_requests, [])

    async def test_redirects_to_the_github_cdn_are_followed(self) -> None:
        async def redirecting(request: httpx.Request) -> httpx.Response:
            self.download_requests.append(request)
            if request.url.host == "github.com":
                return httpx.Response(302, headers={"Location": "https://release-assets.githubusercontent.com/asset/1"})
            return httpx.Response(200, content=b"from the cdn")

        self.module.context.http.client = httpx.AsyncClient(transport=httpx.MockTransport(redirecting), follow_redirects=True)
        path = await self.module.instance.binaries.ensure_binary()

        self.assertEqual(path.read_bytes(), b"from the cdn")
        self.assertEqual(self.download_requests[0].url.host, "github.com")
        self.assertEqual(self.download_requests[1].url.host, "release-assets.githubusercontent.com")

    async def test_failed_download_leaves_no_file(self) -> None:
        cases = {404: NotFoundError, 503: TemporaryError, 403: PermanentError}
        for status, error_class in cases.items():
            with self.subTest(status=status):
                self.download_status = status
                with self.assertRaises(error_class):
                    await self.module.instance.binaries.ensure_binary()
                self.assertEqual(list(self.tag_dir.iterdir()), [])

    async def test_connection_dropped_midway_leaves_no_partial_file(self) -> None:
        self.download_broken = True
        with self.assertRaises(TemporaryError):
            await self.module.instance.binaries.ensure_binary()

        self.assertEqual(list(self.tag_dir.iterdir()), [])

        # The next call tries again
        self.download_broken = False
        path = await self.module.instance.binaries.ensure_binary()
        self.assertEqual(path.read_bytes(), self.download_body)

    async def test_http_client_removes_what_it_wrote_when_it_fails(self) -> None:
        self.download_broken = True
        destination = self.root / "partial.bin"
        with self.assertRaises(TemporaryError):
            await self.module.context.http.download_file(f"{RELEASE_URL}{BINARY_NAME}", destination)

        self.assertFalse(destination.exists())

    async def test_http_client_sends_the_user_agent(self) -> None:
        await self.module.context.http.download_file(f"{RELEASE_URL}{BINARY_NAME}", self.root / "file.bin")

        self.assertTrue(self.download_requests[0].headers["User-Agent"].startswith("OV-Radio/"))


class TestYoutubeUpdate(YoutubeCase):
    async def test_old_timestamp_runs_the_update_first(self) -> None:
        self.use_mode("video")
        self.write_last_update(25)
        await self.resolve(TRACK_REF, SETTINGS)

        calls = self.read_calls()
        self.assertEqual(calls[0], ["-U"])
        self.assertEqual(calls[1][0], "--dump-json")
        self.assertEqual(len(calls), 2)

        # The check counts as done: the next call does not update again
        await self.resolve(TRACK_REF, SETTINGS)
        self.assertEqual(len(self.read_calls()), 3)

    async def test_fresh_timestamp_does_not_update(self) -> None:
        self.use_mode("video")
        self.write_last_update(23)
        await self.resolve(TRACK_REF, SETTINGS)

        self.assertEqual(len(self.read_calls()), 1)
        self.assertEqual(self.read_calls()[0][0], "--dump-json")

    async def test_no_timestamp_runs_the_update(self) -> None:
        self.use_mode("video")
        (self.tag_dir / ".last_update").unlink()
        await self.module.instance.downloader.search("x", 1, SETTINGS)

        self.assertEqual(self.read_calls()[0], ["-U"])

    async def test_the_interval_comes_from_the_setting(self) -> None:
        self.use_mode("video")
        self.write_last_update(2)
        await self.resolve(TRACK_REF, SETTINGS)
        self.assertEqual(len(self.read_calls()), 1)

        settings = dict(SETTINGS)
        settings["update_interval_hours"] = 1
        await self.resolve(TRACK_REF, settings)
        self.assertEqual(self.read_calls()[1], ["-U"])

    async def test_search_and_fetch_update_too(self) -> None:
        self.use_mode("fetch")
        self.write_last_update(30)
        await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)
        self.assertEqual(self.read_calls()[0], ["-U"])

        self.use_mode("playlist")
        self.write_last_update(30)
        await self.module.instance.downloader.search("x", 1, SETTINGS)
        self.assertEqual(self.read_calls()[2], ["-U"])

    async def test_failed_update_is_not_fatal(self) -> None:
        self.use_mode("video")
        self.write_last_update(25)
        with mock.patch.dict(os.environ, {"FAKE_YTDLP_UPDATE": "fail"}):
            with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
                tracks = await self.resolve(TRACK_REF, SETTINGS)

        self.assertEqual(len(tracks), 1)
        self.assertEqual(self.read_calls()[0], ["-U"])
        self.assertIn("unable to update", logs.output[0])

        # It was tried: a broken network is not retried at every call
        self.assertFalse(self.module.instance.binaries.is_update_due(24))

    async def test_update_that_times_out_is_not_fatal(self) -> None:
        self.use_mode("video")
        self.write_last_update(25)
        plugin_module = sys.modules["ov_radio_plugins.youtube_downloader.ytdlp.ytdlp_binaries"]
        with mock.patch.dict(os.environ, {"FAKE_YTDLP_UPDATE": "sleep"}):
            with mock.patch.object(plugin_module, "UPDATE_TIMEOUT_SECONDS", 0.5):
                with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
                    tracks = await self.resolve(TRACK_REF, SETTINGS)

        self.assertEqual(len(tracks), 1)
        self.assertIn("did not finish", logs.output[0])
        self.assertFalse(self.module.instance.binaries.is_update_due(24))


class TestYoutubeWithoutBinary(YoutubeCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()

        # GitHub does not answer
        self.download_status = 503

    async def test_health_says_the_download_failed(self) -> None:
        health = await self.module.instance.health(SETTINGS)

        self.assertFalse(health.ok)
        self.assertIn("answered 503", health.message)
        self.assertIsNone(health.version)

    async def test_resolve_search_and_fetch_raise_the_download_error(self) -> None:
        with self.assertRaises(TemporaryError):
            await self.resolve({"video_id": "x"}, SETTINGS)
        with self.assertRaises(TemporaryError):
            await self.module.instance.downloader.search("x", 3, SETTINGS)
        with self.assertRaises(TemporaryError):
            await self.module.instance.downloader.download(TRACK_REF, self.target_dir, SETTINGS)

    async def test_downloaded_file_that_does_not_run_is_a_health_result(self) -> None:
        self.download_status = 200
        health = await self.module.instance.health(SETTINGS)

        self.assertFalse(health.ok)
        self.assertIsNotNone(health.message)


class TestFindBinaryOrder(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.directory = self.root / "plugin"
        self.path_dir = self.root / "path"
        self.path_dir.mkdir()
        self.platform_tag = "win32_amd64"
        http = ModuleHttpClient(user_agent="test", rate_limits={})
        self.context = ModuleContext(
            name="plugin",
            directory=self.directory,
            http=http,
            logger=mock.Mock(),
            platform_tag=self.platform_tag,
        )
        patcher = mock.patch.dict(os.environ, {"PATH": str(self.path_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_tool(self, directory: Path) -> Path:
        # .cmd on Windows, which is how the fakes run there; an executable file elsewhere
        directory.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            tool = directory / "tool.cmd"
        else:
            tool = directory / "tool"
        tool.write_text("@echo off\r\n", encoding="utf-8")
        tool.chmod(0o755)
        return tool

    def test_platform_folder_then_bin_then_path(self) -> None:
        in_tag = self.make_tool(self.directory / "bin" / self.platform_tag)
        in_bin = self.make_tool(self.directory / "bin")
        in_path = self.make_tool(self.path_dir)

        self.assertEqual(self.context.find_binary("tool"), in_tag)
        in_tag.unlink()
        self.assertEqual(self.context.find_binary("tool"), in_bin)
        in_bin.unlink()
        self.assertEqual(self.context.find_binary("tool"), in_path)
        in_path.unlink()
        self.assertIsNone(self.context.find_binary("tool"))

    def test_folder_of_another_platform_is_ignored(self) -> None:
        self.make_tool(self.directory / "bin" / "linux_x86_64")

        self.assertIsNone(self.context.find_binary("tool"))

    def test_context_takes_the_platform_of_the_machine_by_default(self) -> None:
        self.assertEqual(ModuleContext(name="x", directory=self.directory, http=self.context.http, logger=mock.Mock()).platform_tag, make_platform_tag())


class TestYoutubeSync(YoutubeCase, SyncDatabaseCase):
    # The module of the real plugin over a scratch database, with the fake yt-dlp listing and downloading
    SYNC_SETTINGS = dict(SETTINGS)
    PLAYLIST_REF = {"playlist_id": "PLabcdefghijk"}

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.open_database()
        self.downloader = self.module.instance.downloader
        self.downloader.session_factory = self.plain
        self.downloader.work_dir = self.work_dir / "youtube"
        self.source_id = str(uuid.uuid4())
        self.source = {
            "id": self.source_id,
            "type": "youtube",
            "ref": self.PLAYLIST_REF,
            "options": {},
            "sync_deletes": True,
            "sync_interval_hours": None,
            "synced_at": None,
            "attempted_at": None,
            "last_error": None,
        }

    async def make_youtube_song(self, key: str) -> int:
        return await self.make_song(key, provider="youtube")

    async def find_song_id(self, key: str) -> int | None:
        async with self.plain() as session:
            return await SongIntake(session).find("youtube", key)

    def downloaded_ids(self) -> list[str]:
        # Video ids yt-dlp was asked to download, in order
        ids: list[str] = []
        for call in self.read_calls():
            if "-o" in call:
                ids.append(call[-1].split("v=")[-1])
        return ids

    async def make_list(self) -> int:
        # A playlist whose source already holds the known video, the private one and one that left the playlist
        playlist_id = await self.make_playlist([self.source])
        self.known_id = await self.make_youtube_song("kkkkkkkkkkk")
        self.private_id = await self.make_youtube_song("uuuuuuuuuuu")
        self.gone_id = await self.make_youtube_song("ggggggggggg")
        await self.add_playlist_row(playlist_id, self.known_id, 0, self.source_id)
        await self.add_playlist_row(playlist_id, self.private_id, 1, self.source_id)
        await self.add_playlist_row(playlist_id, self.gone_id, 2, self.source_id)
        return playlist_id

    async def test_new_one_is_added_known_ones_are_kept_and_the_private_one_is_never_downloaded(self) -> None:
        self.use_mode("sync")
        playlist_id = await self.make_list()
        with self.assertRaises(TemporaryError):
            await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        # Only the two unknown available videos were downloaded: the failing one and the new one
        self.assertEqual(self.downloaded_ids(), ["fffffffffff", "nnnnnnnnnnn"])

        # The new song waits for the placement worker with what the listing knew
        new_id = await self.find_song_id("nnnnnnnnnnn")
        song = await self.load_song(new_id)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(song.origin, SongOrigin.PLAYLIST_SYNC)
        self.assertTrue(song.file.startswith("temp://"))
        self.assertEqual(song.title, "Artist - New song")
        self.assertEqual(song.duration, 100)
        self.assertEqual(song.info_hint["raw"], "Artist - New song")
        self.assertEqual(song.info_hint["trust"], "raw")
        self.assertEqual((song.external_ids[0].source, song.external_ids[0].extras), ("youtube_downloader", {"video_id": "nnnnnnnnnnn"}))
        self.assertEqual(self.change_queue.drain(), {("Song", new_id)})
        self.assertIsNone(await self.find_song_id("fffffffffff"))

        # Known songs were not touched, the private one keeps its row, the one that left the playlist loses it, the new one is last
        self.assertEqual(await self.count_songs(), 4)
        self.assertEqual(
            await self.read_rows(playlist_id),
            [(self.known_id, self.source_id), (self.private_id, self.source_id), (new_id, self.source_id)],
        )

        # Work folders are always removed
        self.assertEqual(list((self.work_dir / "youtube").iterdir()), [])

    async def test_one_that_fails_does_not_stop_the_rest_and_the_error_says_which(self) -> None:
        self.use_mode("sync")
        playlist_id = await self.make_list()
        with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
            with self.assertRaises(TemporaryError) as context:
                await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        # A temporary failure is logged as a warning without traceback
        failed_records = []
        for record in logs.records:
            if "Entry fffffffffff failed" in record.getMessage():
                failed_records.append(record)
        self.assertEqual(len(failed_records), 1)
        self.assertIsNone(failed_records[0].exc_info)

        # The failing video was the first of the listing and the new one after it was still added
        self.assertIn("1 entries failed", str(context.exception))
        self.assertIn("fffffffffff", str(context.exception))
        self.assertIn("HTTP Error 429", str(context.exception))
        self.assertIsNotNone(await self.find_song_id("nnnnnnnnnnn"))

    async def test_a_failure_that_is_not_temporary_makes_the_error_permanent(self) -> None:
        self.use_mode("sync_permanent_failure")
        playlist_id = await self.make_list()
        with self.assertLogs("ov_radio.modules.youtube_downloader", level="WARNING") as logs:
            with self.assertRaises(PermanentError) as context:
                await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        # A failure that is not temporary is logged with its traceback
        failed_records = []
        for record in logs.records:
            if "Entry fffffffffff failed" in record.getMessage():
                failed_records.append(record)
        self.assertEqual(len(failed_records), 1)
        self.assertIsNotNone(failed_records[0].exc_info)
        self.assertIsInstance(failed_records[0].exc_info[1], PermanentError)

        self.assertNotIsInstance(context.exception, TemporaryError)
        self.assertIn("fffffffffff", str(context.exception))
        self.assertIsNotNone(await self.find_song_id("nnnnnnnnnnn"))

    async def test_nothing_failing_gives_no_error_and_a_second_sync_downloads_nothing_new(self) -> None:
        self.use_mode("sync")
        playlist_id = await self.make_list()

        # The failing video is unknown and keeps failing; remove it from the listing by making it a known song
        await self.make_youtube_song("fffffffffff")
        await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)
        first_calls = self.downloaded_ids()
        await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        self.assertEqual(first_calls, ["nnnnnnnnnnn"])
        self.assertEqual(self.downloaded_ids(), ["nnnnnnnnnnn"])
        self.assertEqual(await self.count_songs(), 5)
        self.assertEqual(len(await self.read_rows(playlist_id)), 4)

    async def test_an_unavailable_video_that_is_not_known_is_neither_downloaded_nor_listed(self) -> None:
        self.use_mode("sync")
        playlist_id = await self.make_playlist([self.source])
        with self.assertRaises(TemporaryError):
            await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        # The failing one, the new one and the one that was not known either are downloaded; the private one never
        self.assertEqual(self.downloaded_ids(), ["fffffffffff", "nnnnnnnnnnn", "kkkkkkkkkkk"])
        self.assertIsNone(await self.find_song_id("uuuuuuuuuuu"))
        rows = await self.read_rows(playlist_id)
        self.assertEqual(rows, [(await self.find_song_id("nnnnnnnnnnn"), self.source_id), (await self.find_song_id("kkkkkkkkkkk"), self.source_id)])

    async def test_without_a_playlist_the_songs_are_single_downloads(self) -> None:
        self.use_mode("sync")
        with self.assertRaises(TemporaryError):
            await self.downloader.sync(self.source, None, self.SYNC_SETTINGS)

        song = await self.load_song(await self.find_song_id("nnnnnnnnnnn"))
        self.assertEqual(song.origin, SongOrigin.SINGLE_DOWNLOAD)

    async def test_a_playlist_that_does_not_exist_on_youtube_is_not_found_and_adds_nothing(self) -> None:
        self.use_mode("missing_playlist")
        playlist_id = await self.make_playlist([self.source])
        with self.assertRaises(NotFoundError):
            await self.downloader.sync(self.source, playlist_id, self.SYNC_SETTINGS)

        self.assertEqual(await self.count_songs(), 0)

    async def test_a_playlist_deleted_here_is_not_found_but_the_songs_added_stay(self) -> None:
        self.use_mode("sync")
        await self.make_youtube_song("fffffffffff")
        with self.assertRaises(NotFoundError) as context:
            await self.downloader.sync(self.source, 9999, self.SYNC_SETTINGS)

        self.assertIn("Playlist 9999", str(context.exception))
        self.assertIsNotNone(await self.find_song_id("nnnnnnnnnnn"))

    async def test_the_worker_retries_and_writes_the_summary_in_last_error(self) -> None:
        self.use_mode("sync")
        await self.set_setting("modules.youtube_downloader.js_runtime_enabled", False)
        playlist_id = await self.make_list()
        queue = SyncQueue()
        worker = SyncWorker(self.plain, self.registry, queue, retry_delays=(0.0, 0.0, 0.0))
        with self.assertLogs("ov_radio.workers.sync_worker", level="WARNING"):
            await worker.run_job(SyncJob(playlist_id=playlist_id, source=self.source, origin=SongOrigin.PLAYLIST_SYNC))

        # Four attempts: the first added the new song, the others found it known and the failing one failed again
        source = (await self.read_sources(playlist_id))[0]
        self.assertIn("1 entries failed", source["last_error"])
        self.assertIn("HTTP Error 429", source["last_error"])
        self.assertIsNone(source["synced_at"])
        self.assertEqual(self.downloaded_ids(), ["fffffffffff", "nnnnnnnnnnn", "fffffffffff", "fffffffffff", "fffffffffff"])


if __name__ == "__main__":
    unittest.main()
