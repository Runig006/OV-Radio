import asyncio
import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.database import worker_session_factory
from ov_radio.models.song import FileStatus, Song
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.file_service import FileService
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.system.change_queue import ChangeQueue, get_change_queue

logger = logging.getLogger(__name__)

# Hours between two looks; 0 switches the worker off
HOURS_KEY = "files.missing_check_hours"
DEFAULT_HOURS = 3

# The first look waits a while after the start, so the app is up before the storages are listed
FIRST_CHECK_SECONDS = 5 * 60

# While the worker is off, or its setting cannot be read, it reads the setting again after this
IDLE_SECONDS = 15 * 60

# The songs whose file is looked for: the ones in the catalog, and the missing ones, which may have it back
CATALOG_STATUSES = (FileStatus.PLACED, FileStatus.ALTERED)
CHECKED_STATUSES = (FileStatus.PLACED, FileStatus.ALTERED, FileStatus.MISSING)


class MissingFileWorker:
    # Every few hours looks for the song files that are gone from their storage: a song in the catalog whose file is gone
    # becomes MISSING, and a MISSING one whose file is back returns to the catalog, ALTERED so it is placed again. Each
    # storage is listed once. A file the listing does not have is looked for alone before its song changes, so one the
    # placement worker moved meanwhile is not taken for gone; and a song changes only if it still has the ref and the
    # status it was read with

    def __init__(self, session_factory: async_sessionmaker, file_service: FileService, queue: ChangeQueue) -> None:
        self.session_factory = session_factory
        self.file_service = file_service
        self.queue = queue

    async def register_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(HOURS_KEY, "int", DEFAULT_HOURS, {"min": 0})

    async def run(self) -> None:
        # Cancellation propagates from the sleeps; a look that fails is logged, and the next one comes as usual
        await asyncio.sleep(FIRST_CHECK_SECONDS)
        while True:
            hours = await self.read_hours()
            if hours is None or hours <= 0:
                await asyncio.sleep(IDLE_SECONDS)
                continue
            try:
                await self.check_files()
            except Exception:
                logger.exception("Looking for the song files that are gone failed")
            await asyncio.sleep(hours * 3600)

    async def read_hours(self) -> int | None:
        # None when it cannot be read or it is not a whole number: the worker waits as if it were off
        try:
            async with self.session_factory() as session:
                hours = await SettingService(session).get_value(HOURS_KEY)
        except Exception:
            logger.exception(f"Reading {HOURS_KEY} failed, trying again in {IDLE_SECONDS} s")
            return None
        if not isinstance(hours, int):
            logger.error(f"{HOURS_KEY} is {hours!r}, not a whole number: the worker waits as if it were off")
            return None
        return hours

    async def check_files(self) -> tuple[list[int], list[int]]:
        # Answers the songs that went missing and the ones that came back
        songs_by_storage = await self.read_songs_by_storage()
        gone: list[tuple[int, str]] = []
        back: list[tuple[int, str]] = []
        for storage_name, songs in songs_by_storage.items():
            keys = await self.list_keys(storage_name)
            # A storage with no file at all while songs have theirs there is not mounted, or its root is wrong: its songs
            # are left as they are, not all of them made MISSING
            if not keys:
                logger.warning("Storage %s has no file, but %s songs have theirs there: it is not checked", storage_name,
                               len(songs))
                continue
            for song_id, ref, file_status in songs:
                _, key = self.file_service.split_ref(ref)
                if file_status == FileStatus.MISSING and key in keys:
                    back.append((song_id, ref))
                elif file_status != FileStatus.MISSING and key not in keys:
                    gone.append((song_id, ref))

        confirmed_gone = []
        for song_id, ref in gone:
            if not await self.file_service.exists(ref):
                confirmed_gone.append((song_id, ref))
        missing_ids = await self.save_statuses(confirmed_gone, CATALOG_STATUSES, FileStatus.MISSING)
        back_ids = await self.save_statuses(back, (FileStatus.MISSING,), FileStatus.ALTERED)
        if missing_ids:
            logger.warning("Songs %s lost their file", missing_ids)
        if back_ids:
            logger.info("Songs %s have their file back", back_ids)
        for song_id in back_ids:
            self.queue.add("Song", song_id)
        if missing_ids or back_ids:
            get_ws_hub().publish_change("songs", missing_ids + back_ids, [])
        return missing_ids, back_ids

    async def read_songs_by_storage(self) -> dict[str, list[tuple[int, str, int]]]:
        # (id, file, file_status) of every song looked for, by the storage of its file
        statement = select(Song.id, Song.file, Song.file_status)
        statement = statement.where(Song.file_status.in_(CHECKED_STATUSES), Song.file.is_not(None))
        statement = statement.order_by(Song.id)
        songs_by_storage: dict[str, list[tuple[int, str, int]]] = {}
        async with self.session_factory() as session:
            result = await session.execute(statement)
            for song_id, ref, file_status in result.all():
                storage_name, _ = self.file_service.split_ref(ref)
                songs_by_storage.setdefault(storage_name, []).append((song_id, ref, file_status))
        return songs_by_storage

    async def list_keys(self, storage_name: str) -> set[str]:
        keys = set()
        async for key in self.file_service.backend(storage_name).iter_files(""):
            keys.add(key)
        return keys

    async def save_statuses(self, songs: list[tuple[int, str]], from_statuses: tuple[int, ...], file_status: int) -> list[int]:
        # One short transaction per song, so the placement worker never waits long for a lock; a song whose ref or status
        # changed since it was read is left alone
        saved_ids = []
        for song_id, ref in songs:
            statement = update(Song).where(Song.id == song_id, Song.file == ref, Song.file_status.in_(from_statuses))
            statement = statement.values(file_status=file_status)
            async with self.session_factory() as session:
                result = await session.execute(statement)
                await session.commit()
            if result.rowcount:
                saved_ids.append(song_id)
        return saved_ids


def make_missing_file_worker() -> MissingFileWorker:
    # Worker wired to the plain session factory and the cached services
    return MissingFileWorker(worker_session_factory, get_file_service(), get_change_queue())
