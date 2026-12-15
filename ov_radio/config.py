from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OV_RADIO_", env_file=".env")

    # sqlite+aiosqlite:///storage/ov_radio.sqlite3 or mysql+asyncmy://user:password@host/database
    database_url: str

    # Storages by name, e.g. {"local": "file:///srv/catalog", "s3": "s3://bucket/prefix"}; env OV_RADIO_STORAGE_URLS as JSON
    storage_urls: dict[str, str]
    # Storage the catalog is placed in
    catalog_storage: str = "local"
    # Local folder for uploads, downloads and conversions
    work_dir: str

    # S3 configuration
    s3_endpoint_url: str | None = None
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"
    s3_presign_seconds: int = 3600

    # Staging area for uploads and downloads before they reach the catalog
    staging_max_size_mb: int = 2048
    staging_extensions: list[str] = [".opus", ".webp", ".mp3", ".m4a", ".flac", ".ogg", ".wav", ".jpg", ".jpeg", ".png"]
    staging_max_age_hours: int = 24

    def storage_names(self) -> set[str]:
        # Names usable in refs: the configured storages plus the staging one
        names = set(self.storage_urls.keys())
        names.add("temp")
        return names


@lru_cache
def get_settings() -> Settings:
    return Settings()
