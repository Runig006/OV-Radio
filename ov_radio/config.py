from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OV_RADIO_", env_file=".env")

    # Database, sqlite+aiosqlite:///... or mysql+asyncmy://user:password@host/database
    database_url: str

    # Storages by name and the one holding the catalog, OV_RADIO_STORAGE_URLS as JSON
    storage_urls: dict[str, str]
    catalog_storage: str = "local"

    # Local folders
    work_dir: str
    modules_dir: str = "modules"
    logs_dir: str = "logs"

    # The built web app (frontend/dist), served at the root when set; while developing Vite serves it
    frontend_dir: str | None = None

    # Session cookie, the key signs it
    secret_key: str
    cookie_secure: bool = False

    # S3, size of the local cache of its files in MB
    s3_endpoint_url: str | None = None
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"
    s3_cache_max_mb: int = 2048

    # Staging, size in MB and age in hours
    staging_max_size_mb: int = 2048
    staging_extensions: list[str] = [".opus", ".webp", ".mp3", ".m4a", ".flac", ".ogg", ".wav", ".jpg", ".jpeg", ".png"]
    staging_max_age_hours: int = 24

    # Pictures a person uploads (covers, photos), size in MB
    picture_max_size_mb: int = 15

    def storage_names(self) -> set[str]:
        # Names usable in refs: the configured storages plus the staging one
        names = set(self.storage_urls.keys())
        names.add("temp")
        return names


@lru_cache
def get_settings() -> Settings:
    return Settings()
