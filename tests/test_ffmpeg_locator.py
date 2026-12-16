import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from ov_radio.modules.base.context import make_platform_tag
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.modules.base.temporary_error import TemporaryError
from ov_radio.services.files.binaries.ffmpeg_locator import FFMPEG_ASSETS, FfmpegLocator
from tests.fake_downloader import FakeDownloader

HOST_TAG = make_platform_tag()


def make_program(directory: Path, name: str) -> Path:
    # A file that looks like a program to which(): .exe on Windows, the executable bit elsewhere
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = directory / f"{name}.exe"
    else:
        path = directory / name
    path.write_bytes(b"program")
    path.chmod(0o755)
    return path


def make_archive(tag: str) -> bytes:
    # What BtbN publishes for the tag: the members the asset names, ffmpeg and ffprobe
    asset = FFMPEG_ASSETS[tag]
    members = {asset.member: b"FFMPEG"}
    for member, file_name in asset.companions:
        members[member] = b"FFPROBE"
    buffer = io.BytesIO()
    if asset.kind == "zip":
        with zipfile.ZipFile(buffer, "w") as zip_file:
            for name, content in members.items():
                zip_file.writestr(name, content)
    else:
        with tarfile.open(fileobj=buffer, mode="w:xz") as tar_file:
            for name, content in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                tar_file.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class TestFfmpegLocator(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.work_dir = self.root / "work"

        # A PATH with nothing in it unless the test puts something there
        self.path_dir = self.root / "path"
        self.path_dir.mkdir()
        patcher = mock.patch.dict(os.environ, {"PATH": str(self.path_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_pair(self, directory: Path) -> tuple[Path, Path]:
        return make_program(directory, "ffmpeg"), make_program(directory, "ffprobe")

    async def test_the_setting_folder_comes_first(self) -> None:
        self.make_pair(self.path_dir)
        ffmpeg, ffprobe = self.make_pair(self.root / "configured")
        locator = FfmpegLocator(str(self.root / "configured"), self.work_dir)

        paths = await locator.locate()

        self.assertEqual((paths.ffmpeg, paths.ffprobe), (ffmpeg, ffprobe))

    async def test_the_path_is_used_when_the_setting_has_no_programs(self) -> None:
        ffmpeg, ffprobe = self.make_pair(self.path_dir)
        locator = FfmpegLocator(str(self.root / "empty"), self.work_dir)

        paths = await locator.locate()

        self.assertEqual((paths.ffmpeg, paths.ffprobe), (ffmpeg, ffprobe))

    async def test_a_folder_with_only_ffmpeg_does_not_count(self) -> None:
        make_program(self.root / "half", "ffmpeg")
        ffmpeg, ffprobe = self.make_pair(self.path_dir)
        locator = FfmpegLocator(str(self.root / "half"), self.work_dir)

        paths = await locator.locate()

        self.assertEqual(paths.ffprobe, ffprobe)

    async def test_nothing_found_downloads_a_build_into_the_work_dir_once(self) -> None:
        if HOST_TAG not in FFMPEG_ASSETS:
            self.skipTest(f"there is no build to download for {HOST_TAG}")
        downloader = FakeDownloader(make_archive(HOST_TAG))
        locator = FfmpegLocator(None, self.work_dir, downloader=downloader)

        paths = await locator.locate()
        again = await locator.locate()

        self.assertEqual(downloader.urls, [FFMPEG_ASSETS[HOST_TAG].url])
        self.assertEqual(paths, again)
        self.assertEqual(paths.ffmpeg.parent, self.work_dir / "bin" / "ffmpeg")
        self.assertEqual(paths.ffmpeg.read_bytes(), b"FFMPEG")
        self.assertEqual(paths.ffprobe.read_bytes(), b"FFPROBE")

        # Another locator finds what the first one left, without downloading
        second_downloader = FakeDownloader(error=AssertionError("must not download"))
        found = await FfmpegLocator(None, self.work_dir, downloader=second_downloader).locate()
        self.assertEqual(found, paths)
        self.assertEqual(second_downloader.urls, [])

    async def test_a_download_that_fails_leaves_nothing_behind(self) -> None:
        if HOST_TAG not in FFMPEG_ASSETS:
            self.skipTest(f"there is no build to download for {HOST_TAG}")
        locator = FfmpegLocator(None, self.work_dir, downloader=FakeDownloader(error=TemporaryError("no network")))

        with self.assertRaises(TemporaryError):
            await locator.locate()

        self.assertEqual(list((self.work_dir / "bin" / "ffmpeg").iterdir()), [])

    async def test_macos_has_no_download_and_the_error_asks_for_the_path(self) -> None:
        downloader = FakeDownloader(error=AssertionError("must not download"))
        locator = FfmpegLocator(None, self.work_dir, platform_tag="darwin_arm64", downloader=downloader)

        with self.assertRaises(PermanentError) as context:
            await locator.locate()

        self.assertIn("PATH", str(context.exception))
        self.assertIn("OV_RADIO_FFMPEG_DIR", str(context.exception))
        self.assertEqual(downloader.urls, [])

    async def test_every_build_asks_for_both_programs_of_the_same_archive(self) -> None:
        self.assertEqual(sorted(FFMPEG_ASSETS), ["linux_aarch64", "linux_x86_64", "win32_amd64"])
        for tag, asset in FFMPEG_ASSETS.items():
            self.assertTrue(asset.url.startswith("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"), tag)
            self.assertEqual(len(asset.companions), 1, tag)
        self.assertEqual(FFMPEG_ASSETS["win32_amd64"].kind, "zip")
        self.assertEqual(FFMPEG_ASSETS["linux_x86_64"].kind, "tar.xz")
        self.assertEqual(FFMPEG_ASSETS["linux_aarch64"].kind, "tar.xz")


if __name__ == "__main__":
    unittest.main()
