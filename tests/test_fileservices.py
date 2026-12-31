import hashlib
import socket
import tempfile
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from moto.server import ThreadedMotoServer
from sqlalchemy.orm import attributes

from ov_radio.casts.catalog_path import CatalogPath, validate_ref
from ov_radio.config import Settings
from ov_radio.services.files.backend_builder import make_file_service, make_storage_backend
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PathBuilder
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.s3_backend import S3Backend
from ov_radio.services.files.backends.staging_files_backend import StagingFilesBackend
from ov_radio.services.files.backends.stored_file import StoredFile
from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import Song

BUCKET = "ov-radio-test"
CACHE_BUCKET = "ov-radio-cache-test"
CACHE_MAX_BYTES = 1024 * 1024
ARTIST_DIR = "H\u00e9roes del Silencio (1)"
SONG_KEY = ARTIST_DIR + "/music/files/03 - Entre dos tierras (5).opus"
MOVED_KEY = ARTIST_DIR + "/music/files/04 - Nueva ruta (5).opus"


def find_free_port() -> int:
    # Free TCP port on localhost
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def read_all(backend: LocalBackend | S3Backend, target: str, start: int, end: int | None) -> bytes:
    # Join the chunks of read_range
    data = b""
    async for chunk in backend.read_range(target, start, end):
        data += chunk
    return data


async def list_keys(backend: LocalBackend | S3Backend, prefix: str) -> list[str]:
    # Keys listed under prefix
    keys: list[str] = []
    async for key in backend.iter_files(prefix):
        keys.append(key)
    return keys


async def list_stored_files(backend: LocalBackend | S3Backend, prefix: str) -> list[StoredFile]:
    # Files listed under prefix, with their size, time and md5
    stored_files: list[StoredFile] = []
    async for stored_file in backend.iter_stored_files(prefix):
        stored_files.append(stored_file)
    return stored_files


class BackendChecks(unittest.IsolatedAsyncioTestCase):
    # Shared check routine, identical assertions for every backend

    async def check_backend(self, backend: LocalBackend | S3Backend, work_dir: Path, knows_md5: bool) -> None:
        content = b"0123456789"

        # Put consumes the work file
        work_file = work_dir / "first.tmp"
        work_file.write_bytes(content)
        await backend.put(work_file, SONG_KEY)
        self.assertFalse(work_file.exists())
        self.assertTrue(await backend.exists(SONG_KEY))

        # Put on an existing target fails
        second_file = work_dir / "second.tmp"
        second_file.write_bytes(content)
        with self.assertRaises(FileExistsError):
            await backend.put(second_file, SONG_KEY)

        # Ranges, end inclusive
        self.assertEqual(await read_all(backend, SONG_KEY, 2, 5), b"2345")
        self.assertEqual(await read_all(backend, SONG_KEY, 7, None), b"789")

        # Listing
        self.assertEqual(await list_keys(backend, ARTIST_DIR), [SONG_KEY])

        # Listing with size and time; the md5 only from a storage that knows it without reading the file
        stored_files = await list_stored_files(backend, ARTIST_DIR)
        self.assertEqual(len(stored_files), 1)
        self.assertEqual(stored_files[0].key, SONG_KEY)
        self.assertEqual(stored_files[0].size, len(content))
        self.assertLess(abs(datetime.now(UTC) - stored_files[0].modified_at), timedelta(minutes=5))
        expected_md5 = hashlib.md5(content).hexdigest() if knows_md5 else None
        self.assertEqual(stored_files[0].md5, expected_md5)

        # Looking for a batch of keys: the ones there, by key, also when the batch is that key alone
        missing_before = ARTIST_DIR + "/music/files/00 - Missing (1).opus"
        missing_after = "Z (9)/missing.opus"
        files_by_key = await backend.find_stored_files([missing_after, SONG_KEY, missing_before])
        self.assertEqual(list(files_by_key), [SONG_KEY])
        self.assertEqual(files_by_key[SONG_KEY], stored_files[0])
        self.assertEqual(list(await backend.find_stored_files([SONG_KEY])), [SONG_KEY])
        self.assertEqual(await backend.find_stored_files([missing_before]), {})
        self.assertEqual(await backend.find_stored_files([]), {})

        # Move
        await backend.move(SONG_KEY, MOVED_KEY)
        self.assertFalse(await backend.exists(SONG_KEY))
        self.assertTrue(await backend.exists(MOVED_KEY))

        # Read-only local path
        async with backend.open_local(MOVED_KEY) as local_path:
            self.assertEqual(local_path.read_bytes(), content)

        # Editable local path persists on normal exit
        async with backend.edit_local(MOVED_KEY) as local_path:
            local_path.write_bytes(local_path.read_bytes() + b"X")
        self.assertEqual(await read_all(backend, MOVED_KEY, 0, None), content + b"X")

        # Trash
        await backend.trash(MOVED_KEY)
        self.assertFalse(await backend.exists(MOVED_KEY))
        self.assertEqual(await list_keys(backend, ARTIST_DIR), [])

        # Emptying the trash keeps what went there less than the limit ago; a limit a minute ahead takes everything
        self.assertEqual(await backend.empty_trash(timedelta(days=1)), 0)
        self.assertEqual(await backend.empty_trash(timedelta(minutes=-1)), 1)
        self.assertEqual(await backend.empty_trash(timedelta(minutes=-1)), 0)

        # Removing a missing key is fine
        await backend.remove("missing/key.opus")


class TestLocalBackend(BackendChecks):
    # Local backend on a temporary directory

    async def test_local_backend(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            temp_path = Path(temp_name)
            work_dir = temp_path / "work"
            work_dir.mkdir()
            backend = LocalBackend(temp_path / "catalog", work_dir)
            await self.check_backend(backend, work_dir, False)


class TestS3Backend(BackendChecks):
    # S3 backend on a moto server

    server: ThreadedMotoServer
    endpoint: str

    @classmethod
    def setUpClass(cls) -> None:
        # Moto server on a free port
        port = find_free_port()
        cls.server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
        cls.server.start()
        cls.endpoint = f"http://127.0.0.1:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    async def test_s3_backend(self) -> None:
        session = S3Backend.make_session("testing", "testing", "us-east-1")

        # Bucket through an aioboto3 client
        async with session.client("s3", endpoint_url=self.endpoint) as client:
            await client.create_bucket(Bucket=BUCKET)

        with tempfile.TemporaryDirectory() as temp_name:
            work_dir = Path(temp_name) / "work"
            work_dir.mkdir()
            backend = S3Backend(
                bucket=BUCKET,
                prefix="catalog",
                work_dir=work_dir,
                session=session,
                endpoint_url=self.endpoint,
                cache_max_bytes=CACHE_MAX_BYTES,
            )
            await self.check_backend(backend, work_dir, True)

    async def test_s3_cache(self) -> None:
        # A put and an edit leave their file as the cached copy, a read uses it, and the oldest copies go over the limit
        session = S3Backend.make_session("testing", "testing", "us-east-1")
        async with session.client("s3", endpoint_url=self.endpoint) as client:
            await client.create_bucket(Bucket=CACHE_BUCKET)

        with tempfile.TemporaryDirectory() as temp_name:
            work_dir = Path(temp_name) / "work"
            work_dir.mkdir()
            backend = S3Backend(
                bucket=CACHE_BUCKET,
                prefix="catalog",
                work_dir=work_dir,
                session=session,
                endpoint_url=self.endpoint,
                cache_max_bytes=15,
            )
            content = b"0123456789"
            first_file = work_dir / "first.tmp"
            first_file.write_bytes(content)
            await backend.put(first_file, SONG_KEY)
            self.assertEqual(len(list(backend.cache_dir.iterdir())), 1)

            async with backend.open_local(SONG_KEY) as first_path:
                self.assertEqual(first_path.parent, backend.cache_dir)
                self.assertEqual(first_path.read_bytes(), content)

            # The edited object has a new ETag: the next read takes the copy of the edit, not the old one
            async with backend.edit_local(SONG_KEY) as local_path:
                local_path.write_bytes(content + b"X")
            async with backend.open_local(SONG_KEY) as edited_path:
                self.assertNotEqual(edited_path, first_path)
                self.assertEqual(edited_path.read_bytes(), content + b"X")
            self.assertEqual(list(backend.cache_dir.iterdir()), [edited_path])

            # A second object does not fit with the first one: only the newest stays
            second_file = work_dir / "second.tmp"
            second_file.write_bytes(content)
            await backend.put(second_file, MOVED_KEY)
            async with backend.open_local(MOVED_KEY) as second_path:
                self.assertEqual(list(backend.cache_dir.iterdir()), [second_path])

            # A missing object is a missing file
            with self.assertRaises(FileNotFoundError):
                async with backend.open_local("missing/key.opus"):
                    pass


class TestFactory(unittest.TestCase):
    # Factory chooses the backend by URL scheme

    def make_settings(self, storage_urls: dict[str, str], catalog_storage: str = "local") -> Settings:
        return Settings(
            database_url="sqlite+aiosqlite:///:memory:",
            storage_urls=storage_urls,
            catalog_storage=catalog_storage,
            work_dir="work",
            s3_access_key="testing",
            s3_secret_key="testing",
        )

    def test_factory_local(self) -> None:
        settings = self.make_settings({"local": "file:///srv/catalog"})
        backend = make_storage_backend("file:///srv/catalog", settings)
        self.assertIsInstance(backend, LocalBackend)

    def test_factory_s3(self) -> None:
        settings = self.make_settings({"s3": "s3://ov-radio-test/catalog"}, "s3")
        backend = make_storage_backend("s3://ov-radio-test/catalog", settings)
        self.assertIsInstance(backend, S3Backend)

    def test_factory_unknown_scheme(self) -> None:
        settings = self.make_settings({"local": "file:///srv/catalog"})
        with self.assertRaises(ValueError):
            make_storage_backend("http://invalid/scheme", settings)

    def test_file_service_backends(self) -> None:
        settings = self.make_settings({"local": "file:///srv/catalog", "s3": "s3://ov-radio-test/catalog"})
        service = make_file_service(settings)
        self.assertEqual(set(service.backends.keys()), {"local", "s3", "temp"})
        self.assertIsInstance(service.backends["local"], LocalBackend)
        self.assertIsInstance(service.backends["s3"], S3Backend)
        self.assertIsInstance(service.backends["temp"], StagingFilesBackend)

    def test_file_service_temp_reserved(self) -> None:
        settings = self.make_settings({"local": "file:///srv/catalog", "temp": "file:///srv/other"})
        with self.assertRaises(ValueError):
            make_file_service(settings)

    def test_file_service_catalog_storage_missing(self) -> None:
        settings = self.make_settings({"local": "file:///srv/catalog"}, "other")
        with self.assertRaises(ValueError):
            make_file_service(settings)

    def test_file_service_invalid_name(self) -> None:
        for name in ["Local", "1x"]:
            settings = self.make_settings({"local": "file:///srv/catalog", name: "file:///srv/other"})
            with self.assertRaises(ValueError, msg=name):
                make_file_service(settings)


class TestLayout(unittest.TestCase):
    # Pure layout on in-memory objects

    def make_artist(self) -> Artist:
        artist = Artist()
        artist.id = 12
        artist.name = "H\u00e9roes del Silencio"
        return artist

    def make_album_song(self, disc: int) -> tuple[Song, AlbumSong]:
        artist = self.make_artist()

        album_artist = AlbumArtist()
        album_artist.sort = 0
        attributes.set_committed_value(album_artist, "artist", artist)

        album = Album()
        album.id = 34
        album.name = "Senderos de traici\u00f3n"
        attributes.set_committed_value(album, "album_artists", [album_artist])

        song = Song()
        song.id = 56
        song.title = "Entre dos tierras"

        album_song = AlbumSong()
        album_song.disc = disc
        album_song.track = 3
        album_song.is_primary = True
        attributes.set_committed_value(album_song, "album", album)

        attributes.set_committed_value(song, "album_songs", [album_song])
        attributes.set_committed_value(song, "artist_songs", [])
        return song, album_song

    def test_song_file_disc_1(self) -> None:
        song, album_song = self.make_album_song(1)
        expected = (
            "H\u00e9roes del Silencio (12)/Senderos de traici\u00f3n (34)"
            "/music/files/03 - Entre dos tierras (56).opus"
        )
        self.assertEqual(PathBuilder.song_file(song), expected)

    def test_song_file_disc_2(self) -> None:
        song, album_song = self.make_album_song(2)
        expected = (
            "H\u00e9roes del Silencio (12)/Senderos de traici\u00f3n (34)"
            "/music/files/2-03 - Entre dos tierras (56).opus"
        )
        self.assertEqual(PathBuilder.song_file(song), expected)

    def test_song_dir_and_file_name_without_id(self) -> None:
        song, album_song = self.make_album_song(2)
        self.assertEqual(PathBuilder.song_dir(song, False), "H\u00e9roes del Silencio/Senderos de traici\u00f3n")
        self.assertEqual(PathBuilder.song_file_name(song, ".opus", False), "2-03 - Entre dos tierras.opus")

    def test_song_file_artist_only(self) -> None:
        artist = self.make_artist()

        song = Song()
        song.id = 78
        song.title = "Maldito duende"

        artist_song = ArtistSong()
        artist_song.is_primary = True
        attributes.set_committed_value(artist_song, "artist", artist)

        attributes.set_committed_value(song, "album_songs", [])
        attributes.set_committed_value(song, "artist_songs", [artist_song])

        expected = "H\u00e9roes del Silencio (12)/music/files/Maldito duende (78).opus"
        self.assertEqual(PathBuilder.song_file(song), expected)

    def test_song_file_no_primary(self) -> None:
        song = Song()
        song.id = 1
        song.title = "Nada"
        attributes.set_committed_value(song, "album_songs", [])
        attributes.set_committed_value(song, "artist_songs", [])
        self.assertEqual(PathBuilder.song_file(song), "_Unknown/music/files/Nada (1).opus")

    def test_folder_name(self) -> None:
        self.assertEqual(PathBuilder.folder_name("AC/DC", 7), "ACDC (7)")
        self.assertEqual(PathBuilder.folder_name("AC/DC", 7, False), "ACDC")
        self.assertEqual(PathBuilder.folder_name("", 1), "_ (1)")
        self.assertEqual(PathBuilder.folder_name("Test   Name", 2), "Test Name (2)")
        self.assertEqual(PathBuilder.folder_name("Test...", 3), "Test (3)")

    def test_image_file(self) -> None:
        result = PathBuilder.image_file("Artist (1)/images", "abc123")
        self.assertEqual(result, "Artist (1)/images/abc123.webp")


class TestCatalogPath(unittest.TestCase):
    # CatalogPath cast validation

    def test_rejects_invalid(self) -> None:
        cast = CatalogPath()
        invalid_values = ["/abs", "C:/x", "a/../b", "", "a\\..\\b", "\\abs", "local://", "local:///abs", "local://C:/x", "local://a/../b"]
        for value in invalid_values:
            with self.assertRaises(ValueError, msg=value):
                cast.process_bind_param(value, None)

    def test_converts_backslash(self) -> None:
        cast = CatalogPath()
        self.assertEqual(cast.process_bind_param("local://a\\b", None), "local://a/b")
        self.assertIsNone(cast.process_bind_param(None, None))


class TestValidateRef(unittest.TestCase):
    # Full refs "<storage name>://<key>"

    def test_ok(self) -> None:
        self.assertEqual(validate_ref("local://a/b.opus"), "local://a/b.opus")
        self.assertEqual(validate_ref("temp://x.opus", {"local", "temp"}), "temp://x.opus")
        self.assertEqual(validate_ref("s3_2://a\\b.opus"), "s3_2://a/b.opus")

    def test_missing_separator(self) -> None:
        with self.assertRaises(ValueError):
            validate_ref("local/a.opus")

    def test_bad_name(self) -> None:
        for value in ["Local://a.opus", "1x://a.opus", "://a.opus", "a-b://a.opus"]:
            with self.assertRaises(ValueError, msg=value):
                validate_ref(value)

    def test_unknown_name(self) -> None:
        with self.assertRaises(ValueError):
            validate_ref("nope://a.opus", {"local", "temp"})

    def test_bad_key(self) -> None:
        with self.assertRaises(ValueError):
            validate_ref("local://a/../b.opus")


def make_old_uuid7(moment: datetime) -> uuid.UUID:
    # Version 7 uuid with the timestamp of a past moment
    ms = int(moment.timestamp() * 1000)
    return uuid.UUID(int=(ms << 80) | (7 << 76) | (2 << 62))


def make_staging(root: Path, max_size: int) -> StagingFilesBackend:
    # Staging backend on a local folder
    work_dir = root / "work"
    inner = LocalBackend(root / "temp", work_dir)
    return StagingFilesBackend(inner, "temp", max_size, frozenset({".opus", ".mp3"}))


def make_work_file(root: Path, name: str, content: bytes) -> Path:
    # File to be staged
    work_dir = root / "work"
    work_dir.mkdir(exist_ok=True)
    local = work_dir / name
    local.write_bytes(content)
    return local


class TestStaging(unittest.IsolatedAsyncioTestCase):
    # Staging backend on a temporary directory

    async def test_stage_ok(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            staging = make_staging(root, 1000)
            local = make_work_file(root, "song.OPUS", b"abc")

            ref = await staging.stage(local)

            self.assertTrue(ref.startswith("temp://"))
            key = ref[len("temp://"):]
            self.assertTrue(key.endswith(".opus"))
            self.assertTrue(await staging.inner.exists(key))
            self.assertFalse(local.exists())

    async def test_stage_bad_extension(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            staging = make_staging(root, 1000)
            local = make_work_file(root, "song.exe", b"abc")

            with self.assertRaises(ValueError):
                await staging.stage(local)
            self.assertTrue(local.exists())

    async def test_stage_too_big(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            staging = make_staging(root, 2)
            local = make_work_file(root, "song.opus", b"abc")

            with self.assertRaises(ValueError):
                await staging.stage(local)
            self.assertTrue(local.exists())

    async def test_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            staging = make_staging(root, 1000)
            now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)

            # Old uuid7, fresh uuid7 and a file that is not a uuid
            old_key = f"{make_old_uuid7(now - timedelta(hours=48))}.opus"
            fresh_key = f"{make_old_uuid7(now - timedelta(hours=1))}.opus"
            other_key = "notes.opus"
            for index, key in enumerate([old_key, fresh_key, other_key]):
                local = make_work_file(root, f"file{index}.tmp", b"abc")
                await staging.put(local, key)

            removed = await staging.cleanup(timedelta(hours=24), set(), now)

            self.assertEqual(removed, 1)
            self.assertFalse(await staging.exists(old_key))
            self.assertTrue(await staging.exists(fresh_key))
            self.assertTrue(await staging.exists(other_key))

    async def test_cleanup_keeps_the_refs_it_is_told_to_keep(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            staging = make_staging(root, 1000)
            now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)

            # Two old files, one of them waits for a song
            kept_key = f"{make_old_uuid7(now - timedelta(hours=72))}.opus"
            dropped_key = f"{make_old_uuid7(now - timedelta(hours=48))}.opus"
            for index, key in enumerate([kept_key, dropped_key]):
                local = make_work_file(root, f"file{index}.tmp", b"abc")
                await staging.put(local, key)

            removed = await staging.cleanup(timedelta(hours=24), {f"temp://{kept_key}"}, now)

            self.assertEqual(removed, 1)
            self.assertTrue(await staging.exists(kept_key))
            self.assertFalse(await staging.exists(dropped_key))


class TestFileService(unittest.IsolatedAsyncioTestCase):
    # File service over a local temp and a local catalog

    def make_service(self, root: Path) -> tuple[FileService, StagingFilesBackend, LocalBackend]:
        staging = make_staging(root, 1000)
        catalog = LocalBackend(root / "catalog", root / "work")
        service = FileService({"catalog": catalog, "temp": staging}, root / "work")
        return service, staging, catalog

    async def test_transfer_temp_to_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            service, staging, catalog = self.make_service(root)
            local = make_work_file(root, "song.opus", b"abc")

            source_ref = await staging.stage(local)
            target_ref = service.make_ref("catalog", "Artist (1)/music/files/song (3).opus")
            await service.transfer(source_ref, target_ref)

            self.assertTrue(await service.exists(target_ref))
            self.assertFalse(await service.exists(source_ref))

    async def test_transfer_inside_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            service, staging, catalog = self.make_service(root)
            local = make_work_file(root, "song.opus", b"abc")
            await catalog.put(local, "a/one.opus")

            await service.transfer("catalog://a/one.opus", "catalog://b/two.opus")

            self.assertFalse(await service.exists("catalog://a/one.opus"))
            self.assertTrue(await service.exists("catalog://b/two.opus"))

    async def test_transfer_existing_target(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            service, staging, catalog = self.make_service(root)
            await catalog.put(make_work_file(root, "one.opus", b"abc"), "a/one.opus")
            source_ref = await staging.stage(make_work_file(root, "two.opus", b"def"))

            with self.assertRaises(FileExistsError):
                await service.transfer(source_ref, "catalog://a/one.opus")

            self.assertTrue(await service.exists(source_ref))
            self.assertEqual(await service.checksum("catalog://a/one.opus"), (hashlib.md5(b"abc").hexdigest(), 3))

    async def test_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            service, staging, catalog = self.make_service(root)
            content = b"0123456789" * 10000
            await catalog.put(make_work_file(root, "big.opus", content), "a/big.opus")

            result = await service.checksum("catalog://a/big.opus")

            self.assertEqual(result, (hashlib.md5(content).hexdigest(), len(content)))

    async def test_split_ref_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            service, staging, catalog = self.make_service(Path(temp_name))
            for ref in ["nope", "x://a", "catalog://../a", "catalog:///abs"]:
                with self.assertRaises(ValueError, msg=ref):
                    service.split_ref(ref)


class TestFileServiceS3(unittest.IsolatedAsyncioTestCase):
    # Transfer from a local temp to a catalog on a moto server

    server: ThreadedMotoServer
    endpoint: str

    @classmethod
    def setUpClass(cls) -> None:
        # Moto server on a free port
        port = find_free_port()
        cls.server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
        cls.server.start()
        cls.endpoint = f"http://127.0.0.1:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    async def test_transfer_to_s3(self) -> None:
        session = S3Backend.make_session("testing", "testing", "us-east-1")
        async with session.client("s3", endpoint_url=self.endpoint) as client:
            await client.create_bucket(Bucket=BUCKET)

        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            work_dir = root / "work"
            work_dir.mkdir()
            catalog = S3Backend(
                bucket=BUCKET,
                prefix="catalog",
                work_dir=work_dir,
                session=session,
                endpoint_url=self.endpoint,
                cache_max_bytes=CACHE_MAX_BYTES,
            )
            staging = make_staging(root, 1000)
            service = FileService({"catalog": catalog, "temp": staging}, work_dir)

            content = b"0123456789"
            source_ref = await staging.stage(make_work_file(root, "song.opus", content))
            target_ref = service.make_ref("catalog", "Artist (1)/music/files/song (3).opus")
            await service.transfer(source_ref, target_ref)

            self.assertTrue(await service.exists(target_ref))
            self.assertFalse(await service.exists(source_ref))
            self.assertEqual(await service.checksum(target_ref), (hashlib.md5(content).hexdigest(), len(content)))


if __name__ == "__main__":
    unittest.main()
