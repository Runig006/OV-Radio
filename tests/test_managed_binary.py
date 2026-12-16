import asyncio
import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import httpx

from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.not_found_error import NotFoundError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.modules.base.temporary_error import TemporaryError
from ov_radio.modules.base.http_client import ModuleHttpClient
from ov_radio.modules.base.managed_archive import ManagedArchive
from ov_radio.modules.base.managed_binary import ManagedBinary
from ov_radio.services.files.binaries.asset import ANY_PLATFORM, Asset

PLATFORM_TAG = "win32_amd64"
URL = "https://downloads.example/tool"
BINARY_NAME = "tool.exe"


class BrokenStream(httpx.AsyncByteStream):
    # A body that starts and then the connection drops
    async def __aiter__(self):
        yield b"partial"
        raise httpx.ReadError("connection dropped")


def make_zip(member: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zip_file:
        zip_file.writestr("other.txt", "not the binary")
        zip_file.writestr(member, content)
    return buffer.getvalue()


def make_tar_gz(member: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar_file:
        info = tarfile.TarInfo(member)
        info.size = len(content)
        tar_file.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class ManagedBinaryCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

        # What the mock of the server answers, and what it was asked
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body = b"PLAIN-BINARY"
        self.delay = 0.0
        self.broken = False

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        await asyncio.sleep(self.delay)
        if self.broken:
            return httpx.Response(200, stream=BrokenStream())
        return httpx.Response(self.status, content=self.body)

    def make_context(self, platform_tag: str = PLATFORM_TAG) -> ModuleContext:
        http = ModuleHttpClient(user_agent="test", rate_limits={})
        http.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle), follow_redirects=True)
        self.addAsyncCleanup(http.aclose)
        return ModuleContext(name="plugin", directory=self.root / "plugin", http=http, logger=mock.Mock(), platform_tag=platform_tag)

    def make_binary(self, assets: dict[str, Asset], platform_tag: str = PLATFORM_TAG, **options) -> ManagedBinary:
        return ManagedBinary(self.make_context(platform_tag), "tool", assets, **options)

    def list_names(self, directory: Path) -> list[str]:
        names = []
        for child in directory.iterdir():
            names.append(child.name)
        return sorted(names)


class TestPlainFile(ManagedBinaryCase):
    async def test_file_is_downloaded_to_the_platform_folder(self) -> None:
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        path = await binary.ensure()

        self.assertEqual(path, self.root / "plugin" / "bin" / PLATFORM_TAG / BINARY_NAME)
        self.assertEqual(path.read_bytes(), b"PLAIN-BINARY")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(str(self.requests[0].url), URL)
        self.assertEqual(self.list_names(path.parent), [BINARY_NAME])
        if sys.platform != "win32":
            self.assertTrue(os.access(path, os.X_OK))

    async def test_linux_file_has_no_extension(self) -> None:
        binary = self.make_binary({"linux_x86_64": Asset(url=URL)}, platform_tag="linux_x86_64")
        path = await binary.ensure()

        self.assertEqual(path.name, "tool")

    async def test_present_file_is_not_downloaded(self) -> None:
        directory = self.root / "plugin" / "bin" / PLATFORM_TAG
        directory.mkdir(parents=True)
        present = directory / BINARY_NAME
        present.write_bytes(b"already here")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})

        path = await binary.ensure()

        self.assertEqual(path, present)
        self.assertEqual(present.read_bytes(), b"already here")
        self.assertEqual(self.requests, [])

    async def test_file_of_another_folder_does_not_count(self) -> None:
        other = self.root / "plugin" / "bin"
        other.mkdir(parents=True)
        (other / BINARY_NAME).write_bytes(b"in bin, not in the platform folder")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        await binary.ensure()

        self.assertEqual(len(self.requests), 1)

    async def test_custom_directory_and_file_name_for_what_is_not_executable(self) -> None:
        directory = self.root / "plugin" / "bin" / "plugins"
        binary = self.make_binary({ANY_PLATFORM: Asset(url=URL)}, directory=directory, file_name="thing.zip", executable=False)
        path = await binary.ensure()

        self.assertEqual(path, directory / "thing.zip")
        self.assertEqual(path.read_bytes(), b"PLAIN-BINARY")

        # Found the second time without asking again
        await binary.ensure()
        self.assertEqual(len(self.requests), 1)


class TestArchives(ManagedBinaryCase):
    async def test_zip_gives_its_member(self) -> None:
        self.body = make_zip("folder/tool.exe", b"FROM-ZIP")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL, kind="zip", member="folder/tool.exe")})
        path = await binary.ensure()

        self.assertEqual(path.read_bytes(), b"FROM-ZIP")

        # The archive and the temporary file are gone, the rest of the zip was never extracted
        self.assertEqual(self.list_names(path.parent), [BINARY_NAME])

    async def test_tar_gz_gives_its_member(self) -> None:
        self.body = make_tar_gz("tool-1.0/bin/tool", b"FROM-TAR")
        binary = self.make_binary({"linux_x86_64": Asset(url=URL, kind="tar.gz", member="tool-1.0/bin/tool")}, platform_tag="linux_x86_64")
        path = await binary.ensure()

        self.assertEqual(path.name, "tool")
        self.assertEqual(path.read_bytes(), b"FROM-TAR")
        self.assertEqual(self.list_names(path.parent), ["tool"])

    async def test_member_that_is_not_in_the_zip_is_permanent_and_leaves_nothing(self) -> None:
        self.body = make_zip("tool.exe", b"x")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL, kind="zip", member="missing.exe")})
        with self.assertRaises(PermanentError) as context:
            await binary.ensure()

        self.assertIn("missing.exe", str(context.exception))
        self.assertEqual(list((self.root / "plugin" / "bin" / PLATFORM_TAG).iterdir()), [])

    async def test_member_that_is_not_in_the_tar_gz_is_permanent_and_leaves_nothing(self) -> None:
        self.body = make_tar_gz("tool", b"x")
        binary = self.make_binary({"linux_x86_64": Asset(url=URL, kind="tar.gz", member="missing")}, platform_tag="linux_x86_64")
        with self.assertRaises(PermanentError):
            await binary.ensure()

        self.assertEqual(list((self.root / "plugin" / "bin" / "linux_x86_64").iterdir()), [])

    async def test_archive_that_is_not_an_archive_leaves_nothing(self) -> None:
        self.body = b"this is not a zip"
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL, kind="zip", member="tool.exe")})
        with self.assertRaises(zipfile.BadZipFile):
            await binary.ensure()

        self.assertEqual(list((self.root / "plugin" / "bin" / PLATFORM_TAG).iterdir()), [])

    async def test_archive_asset_without_member_is_permanent(self) -> None:
        self.body = make_zip("tool.exe", b"x")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL, kind="zip")})
        with self.assertRaises(PermanentError):
            await binary.ensure()


class TestPlatforms(ManagedBinaryCase):
    async def test_unknown_platform_is_permanent_and_downloads_nothing(self) -> None:
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)}, platform_tag="plan9_mips")
        with self.assertRaises(PermanentError) as context:
            await binary.ensure()

        self.assertEqual(str(context.exception), "no tool build for plan9_mips")
        self.assertEqual(self.requests, [])

    async def test_each_platform_gets_its_own_asset(self) -> None:
        assets = {
            "win32_amd64": Asset(url="https://downloads.example/win"),
            "linux_x86_64": Asset(url="https://downloads.example/linux"),
        }
        for platform_tag, expected in (("win32_amd64", "https://downloads.example/win"), ("linux_x86_64", "https://downloads.example/linux")):
            with self.subTest(platform_tag=platform_tag):
                self.requests.clear()
                binary = self.make_binary(assets, platform_tag=platform_tag)
                await binary.ensure()

                self.assertEqual(str(self.requests[0].url), expected)

    async def test_any_platform_is_the_fallback(self) -> None:
        binary = self.make_binary({ANY_PLATFORM: Asset(url=URL)}, platform_tag="plan9_mips")
        await binary.ensure()

        self.assertEqual(str(self.requests[0].url), URL)


class TestFailures(ManagedBinaryCase):
    async def test_failed_download_leaves_no_file(self) -> None:
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        cases = {404: NotFoundError, 503: TemporaryError, 403: PermanentError}
        for status, error_class in cases.items():
            with self.subTest(status=status):
                self.status = status
                with self.assertRaises(error_class):
                    await binary.ensure()
                self.assertEqual(list((self.root / "plugin" / "bin" / PLATFORM_TAG).iterdir()), [])

    async def test_connection_dropped_midway_leaves_nothing_and_the_next_call_tries_again(self) -> None:
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        self.broken = True
        with self.assertRaises(TemporaryError):
            await binary.ensure()
        self.assertEqual(list((self.root / "plugin" / "bin" / PLATFORM_TAG).iterdir()), [])

        self.broken = False
        path = await binary.ensure()
        self.assertEqual(path.read_bytes(), b"PLAIN-BINARY")

    async def test_failure_while_replacing_leaves_no_temporary_file(self) -> None:
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        with mock.patch("ov_radio.services.files.binaries.binary_fetcher.os.replace", side_effect=OSError("disk says no")):
            with self.assertRaises(OSError):
                await binary.ensure()

        self.assertEqual(list((self.root / "plugin" / "bin" / PLATFORM_TAG).iterdir()), [])


class TestConcurrency(ManagedBinaryCase):
    async def test_concurrent_calls_download_once(self) -> None:
        self.delay = 0.2
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL)})
        paths = await asyncio.gather(binary.ensure(), binary.ensure(), binary.ensure())

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(paths[1], paths[2])

    async def test_concurrent_calls_download_an_archive_once(self) -> None:
        self.delay = 0.2
        self.body = make_zip("tool.exe", b"FROM-ZIP")
        binary = self.make_binary({PLATFORM_TAG: Asset(url=URL, kind="zip", member="tool.exe")})
        paths = await asyncio.gather(binary.ensure(), binary.ensure())

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(paths[0].read_bytes(), b"FROM-ZIP")


def make_source_archive(files: dict[str, bytes], extra_members: list[tarfile.TarInfo] | None = None) -> bytes:
    # A tar.gz like a GitHub source archive: the names are given in full, with their top-level folder
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar_file:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar_file.addfile(info, io.BytesIO(content))
        for member in extra_members or []:
            tar_file.addfile(member)
    return buffer.getvalue()


SOURCE_FILES = {
    "project-1.0/README.md": b"readme",
    "project-1.0/server/package.json": b"{}",
    "project-1.0/server/src/main.ts": b"// main",
    "project-1.0/serverless/other.txt": b"not the folder",
}


class TestManagedArchive(ManagedBinaryCase):
    def make_archive(self, directory: Path | None = None) -> ManagedArchive:
        asset = Asset(url=URL, kind="tar.gz", member="server")
        return ManagedArchive(self.make_context(), "source", asset, directory)

    async def test_the_folder_of_the_member_is_unpacked_without_the_top_folder(self) -> None:
        self.body = make_source_archive(SOURCE_FILES)
        archive = self.make_archive()
        root = await archive.ensure()

        # bin/source/server/..., and nothing of the rest of the archive
        self.assertEqual(root, self.root / "plugin" / "bin" / "source" / "server")
        self.assertEqual((root / "package.json").read_bytes(), b"{}")
        self.assertEqual((root / "src" / "main.ts").read_bytes(), b"// main")
        self.assertEqual(self.list_names(root), ["package.json", "src"])
        self.assertEqual(self.list_names(root.parent), [".complete", "server"])
        self.assertEqual(self.list_names(root.parent.parent), ["source"])

    async def test_a_present_folder_is_not_downloaded_again(self) -> None:
        self.body = make_source_archive(SOURCE_FILES)
        archive = self.make_archive()
        self.assertIsNone(archive.find())
        await archive.ensure()
        await archive.ensure()
        self.assertEqual(archive.find(), self.root / "plugin" / "bin" / "source" / "server")
        self.assertEqual(len(self.requests), 1)

    async def test_concurrent_calls_download_once(self) -> None:
        self.delay = 0.2
        self.body = make_source_archive(SOURCE_FILES)
        archive = self.make_archive()
        await asyncio.gather(archive.ensure(), archive.ensure(), archive.ensure())
        self.assertEqual(len(self.requests), 1)

    async def test_a_custom_directory_is_used(self) -> None:
        self.body = make_source_archive(SOURCE_FILES)
        directory = self.root / "elsewhere" / "folder"
        root = await self.make_archive(directory).ensure()
        self.assertEqual(root, directory / "server")
        self.assertTrue((root / "package.json").is_file())

    async def test_an_archive_without_the_folder_is_permanent_and_leaves_nothing(self) -> None:
        self.body = make_source_archive({"project-1.0/README.md": b"readme"})
        with self.assertRaises(PermanentError) as context:
            await self.make_archive().ensure()

        self.assertIn("no server folder", str(context.exception))
        self.assertEqual(self.list_names(self.root / "plugin" / "bin"), [])

    async def test_a_path_that_leaves_the_folder_is_refused(self) -> None:
        self.body = make_source_archive({"project-1.0/server/../../escaped.txt": b"x", "project-1.0/server/a.txt": b"a"})
        with self.assertRaises(PermanentError) as context:
            await self.make_archive().ensure()

        self.assertIn("unsafe path", str(context.exception))
        self.assertFalse((self.root / "plugin" / "escaped.txt").exists())
        self.assertFalse((self.root / "escaped.txt").exists())
        self.assertEqual(self.list_names(self.root / "plugin" / "bin"), [])

    async def test_links_are_not_unpacked(self) -> None:
        link = tarfile.TarInfo("project-1.0/server/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../outside"
        self.body = make_source_archive(SOURCE_FILES, [link])
        root = await self.make_archive().ensure()
        self.assertEqual(self.list_names(root), ["package.json", "src"])

    async def test_a_failed_download_and_a_broken_archive_leave_nothing_and_the_next_call_tries_again(self) -> None:
        archive = self.make_archive()
        self.status = 503
        with self.assertRaises(TemporaryError):
            await archive.ensure()
        self.status = 200
        self.body = b"this is not a tar.gz"
        with self.assertRaises(Exception):
            await archive.ensure()
        self.assertEqual(self.list_names(self.root / "plugin" / "bin"), [])

        self.body = make_source_archive(SOURCE_FILES)
        root = await archive.ensure()
        self.assertTrue((root / "package.json").is_file())

    async def test_an_asset_without_a_folder_is_permanent(self) -> None:
        archive = ManagedArchive(self.make_context(), "source", Asset(url=URL, kind="tar.gz"))
        self.body = make_source_archive(SOURCE_FILES)
        with self.assertRaises(PermanentError):
            await archive.ensure()
        self.assertEqual(self.list_names(self.root / "plugin" / "bin"), [])

    async def test_an_unpacked_folder_without_the_mark_is_downloaded_again(self) -> None:
        # What an interrupted run could have left: the folder but not its mark
        directory = self.root / "plugin" / "bin" / "source"
        (directory / "server").mkdir(parents=True)
        (directory / "server" / "stale.txt").write_text("old", encoding="utf-8")
        self.body = make_source_archive(SOURCE_FILES)
        root = await self.make_archive().ensure()

        self.assertFalse((root / "stale.txt").exists())
        self.assertTrue((root / "package.json").is_file())


if __name__ == "__main__":
    unittest.main()
