import io
import logging
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.services.files.binaries.asset import Asset
from ov_radio.services.files.binaries.binary_fetcher import BinaryFetcher
from tests.fake_downloader import FakeDownloader

URL = "https://downloads.example/pack"


def make_tar(mode: str, members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as tar_file:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar_file.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def make_zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zip_file:
        for name, content in members.items():
            zip_file.writestr(name, content)
    return buffer.getvalue()


class TestBinaryFetcher(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name) / "bin"

    def make_fetcher(self, downloader: FakeDownloader, asset: Asset) -> BinaryFetcher:
        # Not executable: find() is the file itself, the same on every system
        return BinaryFetcher(
            downloader=downloader,
            logger=logging.getLogger("test"),
            platform_tag="linux_x86_64",
            name="tool",
            assets={"linux_x86_64": asset},
            directory=self.directory,
            file_name="tool",
            executable=False,
        )

    def list_names(self) -> list[str]:
        names = []
        for child in self.directory.iterdir():
            names.append(child.name)
        return sorted(names)

    async def test_tar_xz_gives_the_member_and_the_companions(self) -> None:
        archive = make_tar("w:xz", {"pack-1/bin/tool": b"TOOL", "pack-1/bin/helper": b"HELPER", "pack-1/readme": b"no"})
        asset = Asset(url=URL, kind="tar.xz", member="pack-1/bin/tool", companions=(("pack-1/bin/helper", "helper"),))
        fetcher = self.make_fetcher(FakeDownloader(archive), asset)

        path = await fetcher.ensure()

        self.assertEqual(path, self.directory / "tool")
        self.assertEqual(path.read_bytes(), b"TOOL")
        self.assertEqual((self.directory / "helper").read_bytes(), b"HELPER")
        self.assertEqual(self.list_names(), ["helper", "tool"])

    async def test_zip_gives_the_member_and_the_companions(self) -> None:
        archive = make_zip({"pack/tool.bin": b"TOOL", "pack/helper.bin": b"HELPER"})
        asset = Asset(url=URL, kind="zip", member="pack/tool.bin", companions=(("pack/helper.bin", "helper"),))
        fetcher = self.make_fetcher(FakeDownloader(archive), asset)

        await fetcher.ensure()

        self.assertEqual(self.list_names(), ["helper", "tool"])
        self.assertEqual((self.directory / "helper").read_bytes(), b"HELPER")

    async def test_a_missing_companion_leaves_nothing_behind(self) -> None:
        archive = make_tar("w:xz", {"pack-1/bin/tool": b"TOOL"})
        asset = Asset(url=URL, kind="tar.xz", member="pack-1/bin/tool", companions=(("pack-1/bin/helper", "helper"),))
        fetcher = self.make_fetcher(FakeDownloader(archive), asset)

        with self.assertRaises(PermanentError) as context:
            await fetcher.ensure()

        self.assertIn("pack-1/bin/helper", str(context.exception))
        self.assertEqual(self.list_names(), [])

    async def test_a_present_file_is_not_downloaded_again(self) -> None:
        archive = make_tar("w:xz", {"pack-1/bin/tool": b"TOOL"})
        downloader = FakeDownloader(archive)
        fetcher = self.make_fetcher(downloader, Asset(url=URL, kind="tar.xz", member="pack-1/bin/tool"))

        await fetcher.ensure()
        await fetcher.ensure()

        self.assertEqual(downloader.urls, [URL])


if __name__ == "__main__":
    unittest.main()
