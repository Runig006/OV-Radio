from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

from ov_radio.casts.catalog_path import STORAGE_NAME_PATTERN
from ov_radio.config import Settings, get_settings
from ov_radio.services.files.backends.base_backend import BaseBackend
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.staging_files_backend import StagingFilesBackend


def make_storage_backend(url: str, settings: Settings) -> BaseBackend:
    # Storage backend chosen by the scheme of its url
    parsed = urlparse(url)
    work_dir = Path(settings.work_dir)

    if parsed.scheme == "file":
        # Local file backend
        root = Path(url2pathname(parsed.path))
        return LocalBackend(root, work_dir)

    if parsed.scheme == "s3":
        # S3 backend imported here: aioboto3 is an optional dependency
        from ov_radio.services.files.backends.s3_backend import S3Backend

        # Bucket and key prefix
        bucket = parsed.netloc
        prefix = parsed.path.strip("/")

        # Session from the S3 settings
        session = S3Backend.make_session(
            settings.s3_access_key,
            settings.s3_secret_key,
            settings.s3_region,
        )

        return S3Backend(
            bucket=bucket,
            prefix=prefix,
            work_dir=work_dir,
            session=session,
            endpoint_url=settings.s3_endpoint_url,
            presign_seconds=settings.s3_presign_seconds,
            cache_max_bytes=settings.s3_cache_max_mb * 1024 * 1024,
        )

    raise ValueError(f"Unknown storage scheme: {parsed.scheme}")


def make_staging_backend(settings: Settings) -> StagingFilesBackend:
    # Staging backend on a local folder inside work_dir, limits from the settings
    work_dir = Path(settings.work_dir)
    inner = LocalBackend(work_dir / "temp", work_dir)

    extensions: set[str] = set()
    for extension in settings.staging_extensions:
        extensions.add(extension.lower())

    return StagingFilesBackend(
        inner=inner,
        name="temp",
        max_size=settings.staging_max_size_mb * 1024 * 1024,
        extensions=frozenset(extensions),
    )


def make_storage_backends(settings: Settings, staging: StagingFilesBackend) -> dict[str, BaseBackend]:
    # The catalog storage must be one of the configured ones
    if settings.catalog_storage not in settings.storage_urls:
        raise ValueError(f"catalog_storage is not a configured storage: {settings.catalog_storage}")

    # One backend per configured storage, names checked first
    backends: dict[str, BaseBackend] = {}
    for name, url in settings.storage_urls.items():
        if name == "temp":
            raise ValueError("Storage name 'temp' is reserved for staging")
        if not STORAGE_NAME_PATTERN.match(name):
            raise ValueError(f"Invalid storage name: {name}")
        backends[name] = make_storage_backend(url, settings)

    # Staging storage, always present
    backends["temp"] = staging
    return backends


def make_file_service(settings: Settings) -> FileService:
    # File service over every storage and the staging backend
    backends = make_storage_backends(settings, make_staging_backend(settings))
    return FileService(backends, Path(settings.work_dir))


@lru_cache
def get_staging_backend() -> StagingFilesBackend:
    # Cached staging backend from the settings
    return make_staging_backend(get_settings())


@lru_cache
def get_storage_backends() -> dict[str, BaseBackend]:
    # Cached storage backends by name, "temp" is the cached staging backend
    return make_storage_backends(get_settings(), get_staging_backend())


@lru_cache
def get_file_service() -> FileService:
    # Cached file service sharing the cached backends
    return FileService(get_storage_backends(), Path(get_settings().work_dir))
