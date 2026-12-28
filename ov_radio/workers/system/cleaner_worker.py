import asyncio
import logging
import re
from collections.abc import Coroutine
from datetime import timedelta
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import ColumnElement, Select, String, func, select, type_coerce, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.database.base import Entity, utc_now
from ov_radio.database.change_queue import ChangeQueue, get_change_queue
from ov_radio.database.change_tracker import ALBUM_PICTURE, ARTIST_PICTURE, PLAYLIST_PICTURE
from ov_radio.database.sessions import session_factory, worker_session_factory
from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import FileStatus, Song
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.backends.stored_file import StoredFile
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PLAYLISTS_DIR, UNKNOWN_DIR, VARIOUS_DIR
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.system.file_placement_worker import (
    PICTURE_COLUMNS,
    SONG_PICTURE,
    STAGED_PICTURE_PATTERN,
    STAGING_STORAGE,
    WS_KINDS,
    FilePlacementWorker,
    build_song_layout_options,
    get_file_placement_worker,
)

logger = logging.getLogger(__name__)

# Hours between two passes; 0 switches the cleaner off
INTERVAL_KEY = "cleaner.interval_hours"
DEFAULT_INTERVAL_HOURS = 3

# Days between two passes that read every song file for its md5; 0 never reads them
CHECKSUM_KEY = "cleaner.checksum_days"
DEFAULT_CHECKSUM_DAYS = 7

# Hours a staged file no row uses is kept
TEMP_KEEP_KEY = "files.temp_keep_hours"
DEFAULT_TEMP_KEEP_HOURS = 24

# Days a trashed file is kept; 0 keeps it for ever
TRASH_KEEP_KEY = "files.trash_keep_days"
DEFAULT_TRASH_KEEP_DAYS = 30

# The first pass waits a while after the start, so the app is up before the storages are listed
FIRST_PASS_SECONDS = 5 * 60

# While the cleaner is off, or its setting cannot be read, it reads the setting again after this
IDLE_SECONDS = 15 * 60

# Rows read, refs looked up and rows deleted at a time
BATCH_SIZE = 200

# The songs whose file is looked at: the ones in the catalog, and the missing ones, which may have it back
CATALOG_STATUSES = (FileStatus.PLACED, FileStatus.ALTERED)
CHECKED_STATUSES = (FileStatus.PLACED, FileStatus.ALTERED, FileStatus.MISSING)

# What PathBuilder puts in a storage, and nothing else. The name of an entity ends in " (<id>)": its folder, and the file
# of a song before its extension. A picture is named by its sha1. The music folder is the one of a song without album
# nor artist, of an artist, or of an album under its first artist or under the various ones
ENTITY_NAME = r"[^/]* \(\d+\)"
EXTENSION = r"\.[^/.]+"
PICTURE_FILE = rf"[0-9a-f]{{40}}{EXTENSION}"
MUSIC_FOLDER = (
    rf"(?:{re.escape(UNKNOWN_DIR)}|{ENTITY_NAME}|(?:{re.escape(VARIOUS_DIR)}|{ENTITY_NAME})/{ENTITY_NAME})/music"
)
LAYOUT_KEY_PATTERN = re.compile(
    rf"{MUSIC_FOLDER}/files/{ENTITY_NAME}{EXTENSION}"
    rf"|{MUSIC_FOLDER}/images/(?:{ENTITY_NAME}/)?{PICTURE_FILE}"
    rf"|{ENTITY_NAME}/images/{PICTURE_FILE}"
    rf"|{re.escape(PLAYLISTS_DIR)}/{ENTITY_NAME}/images/{PICTURE_FILE}"
)

# The kind a picture is queued with for the placement worker
PICTURE_KINDS = {
    Album: ALBUM_PICTURE,
    Artist: ARTIST_PICTURE,
    Song: SONG_PICTURE,
    Playlist: PLAYLIST_PICTURE,
}


class CleanerWorker:
    # Every few hours puts right what went wrong behind the back of the other workers, a step after another (see
    # clean_all). It only finds and marks: what has to be written or moved again goes back ALTERED or queued, and the
    # placement worker does it. Rows and files go a batch at a time, and a row changes only if it is still as it was read

    def __init__(
        self,
        session_factory: async_sessionmaker,
        tracked_session_factory: async_sessionmaker,
        file_service: FileService,
        placement_worker: FilePlacementWorker,
        queue: ChangeQueue,
    ) -> None:
        # The plain sessions read and change rows by hand; the deletes go through the services, in tracked sessions, so
        # their files go to the trash
        self.session_factory = session_factory
        self.tracked_session_factory = tracked_session_factory
        self.file_service = file_service
        self.placement_worker = placement_worker
        self.queue = queue

        # When the song files were last read for their md5: the first such pass comes a whole period after the start
        self.checksummed_at = utc_now()

        # The refs of the files of the layout no row held in the last pass
        self.orphan_refs: set[str] = set()

        # A pass asked for by hand wakes the loop; one that runs already is not asked again
        self.pass_requested = asyncio.Event()
        self.is_cleaning = False

    async def register_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(INTERVAL_KEY, "int", DEFAULT_INTERVAL_HOURS, {"min": 0})
        await setting_service.register(CHECKSUM_KEY, "int", DEFAULT_CHECKSUM_DAYS, {"min": 0})
        await setting_service.register(TEMP_KEEP_KEY, "int", DEFAULT_TEMP_KEEP_HOURS, {"min": 1})
        await setting_service.register(TRASH_KEEP_KEY, "int", DEFAULT_TRASH_KEEP_DAYS, {"min": 0})

    async def run(self) -> None:
        # Cancellation propagates from the waits. A pass asked for by hand runs even with the cleaner off, and the next
        # one comes a whole period after it
        is_requested = await self.wait_for_request(FIRST_PASS_SECONDS)
        while True:
            hours = await self.read_whole_number(INTERVAL_KEY)
            is_on = hours is not None and hours > 0
            if not is_on and not is_requested:
                is_requested = await self.wait_for_request(IDLE_SECONDS)
                continue
            await self.clean_all()
            is_requested = await self.wait_for_request(hours * 3600 if is_on else IDLE_SECONDS)

    async def wait_for_request(self, seconds: float) -> bool:
        # Sleeps for the seconds, or until a pass is asked for: True then
        try:
            await asyncio.wait_for(self.pass_requested.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return False
        self.pass_requested.clear()
        return True

    def request_pass(self) -> bool:
        # A pass now, without waiting for the period; False while one runs, which already does it
        if self.is_cleaning:
            return False
        self.pass_requested.set()
        return True

    async def clean_all(self) -> None:
        self.is_cleaning = True
        try:
            await self.run_steps()
        finally:
            self.is_cleaning = False

    async def run_steps(self) -> None:
        await self.run_step("Deleting the songs whose time is over", self.delete_expired())
        storage_names = None
        try:
            storage_names = await self.find_checked_storages()
        except Exception:
            logger.exception("Looking at the storages failed: the files are not looked at this time")
        if storage_names is not None:
            read_md5 = await self.is_checksum_due()
            await self.run_step("Looking at the song files", self.check_songs(storage_names, read_md5))
            await self.run_step("Looking at the pictures", self.check_pictures(storage_names))
            await self.run_step("Trashing the files no row holds", self.trash_orphans(storage_names))
        await self.run_step("Removing the staged files no row uses", self.clean_staging())
        await self.run_step("Emptying the trash", self.empty_trashes())

    async def run_step(self, description: str, step: Coroutine[Any, Any, None]) -> None:
        try:
            await step
        except Exception:
            logger.exception("%s failed", description)

    # region Settings

    async def read_whole_number(self, key: str) -> int | None:
        # None when it cannot be read or it is not a whole number: what it drives waits as if it were off
        try:
            async with self.session_factory() as session:
                value = await SettingService(session).get_value(key)
        except Exception:
            logger.exception(f"Reading {key} failed")
            return None
        if not isinstance(value, int):
            logger.error(f"{key} is {value!r}, not a whole number: what it drives waits as if it were off")
            return None
        return value

    async def is_checksum_due(self) -> bool:
        days = await self.read_whole_number(CHECKSUM_KEY)
        if days is None or days <= 0:
            return False
        return utc_now() - self.checksummed_at >= timedelta(days=days)

    # endregion

    # region Expired

    async def delete_expired(self) -> None:
        # Batch by batch, as a person deletes them: a deleted song leaves the query
        now = utc_now()
        song_query = select(Song.id).where(Song.expires_at < now, Song.deleted_at.is_(None)).order_by(Song.id)
        song_count = 0
        while True:
            song_ids = await self.read_ids(song_query.limit(BATCH_SIZE))
            if not song_ids:
                break
            async with self.tracked_session_factory() as session:
                await SongService(session).delete(song_ids, trash=False)
            song_count = song_count + len(song_ids)

        if song_count:
            logger.info("%s songs whose time was over were deleted", song_count)

    async def read_ids(self, query: Select) -> list[int]:
        async with self.session_factory() as session:
            result = await session.scalars(query)
            return list(result.all())

    # endregion

    # region Storages

    async def find_checked_storages(self) -> list[str]:
        # The storages but staging that have some file. One with none at all is not mounted, or its root is wrong: its
        # rows are left as they are, not all of them made MISSING
        storage_names: list[str] = []
        for storage_name, backend in self.file_service.backends.items():
            if storage_name == STAGING_STORAGE:
                continue
            if await self.has_files(storage_name):
                storage_names.append(storage_name)
                continue
            song_count = await self.count_songs(storage_name)
            if song_count:
                logger.warning("Storage %s has no file, but %s songs have theirs there: it is not checked", storage_name,
                               song_count)
        return storage_names

    async def has_files(self, storage_name: str) -> bool:
        async for _ in self.file_service.backend(storage_name).iter_stored_files(""):
            return True
        return False

    async def count_songs(self, storage_name: str) -> int:
        statement = select(func.count()).select_from(Song).where(
            Song.file_status.in_(CHECKED_STATUSES),
            type_coerce(Song.file, String).startswith(make_storage_prefix(storage_name), autoescape=True),
        )
        async with self.session_factory() as session:
            return await session.scalar(statement)

    async def find_stored_files(self, storage_name: str, refs: list[str]) -> dict[str, StoredFile]:
        # The files of a batch of refs of a storage that are there, by key, in a single look at the storage
        keys = [self.file_service.split_ref(ref)[1] for ref in refs]
        return await self.file_service.backend(storage_name).find_stored_files(keys)

    # endregion

    # region Songs

    async def check_songs(self, storage_names: list[str], read_md5: bool) -> None:
        # Storage by storage, a batch of songs at a time by their path, each batch looked for in the storage at once
        missing_ids: list[int] = []
        back_ids: list[int] = []
        altered_ids: list[int] = []
        for storage_name in storage_names:
            after_ref = make_storage_prefix(storage_name)
            while True:
                songs = await self.read_song_batch(storage_name, after_ref)
                if not songs:
                    break
                after_ref = songs[-1].file
                files_by_key = await self.find_stored_files(storage_name, [song.file for song in songs])
                for song in songs:
                    file_status = await self.find_song_file_status(song, files_by_key, read_md5)
                    if file_status is None or not await self.save_song_status(song, file_status):
                        continue
                    if file_status == FileStatus.MISSING:
                        missing_ids.append(song.id)
                    elif song.file_status == FileStatus.MISSING:
                        back_ids.append(song.id)
                    else:
                        altered_ids.append(song.id)

        if missing_ids:
            logger.warning("Songs %s lost their file", missing_ids)
        if back_ids:
            logger.info("Songs %s have their file back", back_ids)
        if altered_ids:
            logger.warning("Songs %s have a file that is not the one they were left with, or out of its path", altered_ids)
        for song_id in back_ids + altered_ids:
            self.queue.add("Song", song_id)
        changed_ids = missing_ids + back_ids + altered_ids
        if changed_ids:
            get_ws_hub().publish_change("songs", changed_ids, [])
        if read_md5:
            self.checksummed_at = utc_now()

    async def read_song_batch(self, storage_name: str, after_ref: str) -> list[Song]:
        # The next songs of a storage looked at, by path, with what their path hangs from
        async with self.session_factory() as session:
            file = compare_by_bytes(session, Song.file)
            statement = select(Song).where(
                Song.file_status.in_(CHECKED_STATUSES),
                file.startswith(make_storage_prefix(storage_name), autoescape=True),
                file > after_ref,
            )
            statement = statement.options(*build_song_layout_options()).order_by(file).limit(BATCH_SIZE)
            result = await session.scalars(statement)
            return list(result.all())

    async def find_song_file_status(self, song: Song, files_by_key: dict[str, StoredFile], read_md5: bool) -> int | None:
        # The status the song has to take, None when it is right as it is
        _, key = self.file_service.split_ref(song.file)
        stored_file = files_by_key.get(key)
        if song.file_status == FileStatus.MISSING:
            return FileStatus.ALTERED if stored_file is not None else None

        # A file the listing does not have is looked for alone: the placement worker may have moved it meanwhile
        if stored_file is None:
            return None if await self.file_service.exists(song.file) else FileStatus.MISSING

        # An ALTERED song is on its way to the placement worker already
        if song.file_status == FileStatus.ALTERED:
            return None
        return FileStatus.ALTERED if await self.is_song_file_wrong(song, stored_file, read_md5) else None

    async def is_song_file_wrong(self, song: Song, stored_file: StoredFile, read_md5: bool) -> bool:
        # The placement worker takes size and md5 after it writes the tags: a file with others was changed by someone else
        if stored_file.size != song.size:
            return True
        if read_md5:
            md5 = stored_file.md5
            if md5 is None:
                md5, _ = await self.file_service.checksum(song.file)
            if md5 != song.md5:
                return True
        return self.placement_worker.build_song_target_ref(song) != song.file

    async def save_song_status(self, song: Song, file_status: int) -> bool:
        # One short transaction per song, so the placement worker never waits long for a lock; a song whose file, status,
        # size or md5 changed since it was read is left alone
        statement = update(Song).where(
            Song.id == song.id,
            Song.file == song.file,
            Song.file_status == song.file_status,
            Song.size.is_not_distinct_from(song.size),
            Song.md5.is_not_distinct_from(song.md5),
        )
        statement = statement.values(file_status=file_status)
        async with self.session_factory() as session:
            result = await session.execute(statement)
            await session.commit()
        return result.rowcount > 0

    # endregion

    # region Pictures

    async def check_pictures(self, storage_names: list[str]) -> None:
        for model, column_name in PICTURE_COLUMNS.items():
            await self.check_model_pictures(model, column_name, storage_names)

    async def check_model_pictures(self, model: type[Entity], column_name: str, storage_names: list[str]) -> None:
        # A picture in staging or out of its folder is queued for the placement worker; one that is gone leaves its row
        # without picture, so a module may bring another. Storage by storage, a batch of rows at a time by their path
        queued_ids: list[int] = []
        cleared_ids: list[int] = []
        for storage_name in [STAGING_STORAGE, *storage_names]:
            after_ref = make_storage_prefix(storage_name)
            while True:
                rows = await self.read_picture_batch(model, column_name, storage_name, after_ref)
                if not rows:
                    break
                refs = [getattr(row, column_name) for row in rows]
                after_ref = refs[-1]
                if storage_name == STAGING_STORAGE:
                    queued_ids.extend(row.id for row in rows)
                    continue
                files_by_key = await self.find_stored_files(storage_name, refs)
                for row, ref in zip(rows, refs):
                    _, key = self.file_service.split_ref(ref)
                    if key not in files_by_key:
                        if not await self.file_service.exists(ref) and await self.clear_picture(model, column_name, row.id,
                                                                                                ref):
                            cleared_ids.append(row.id)
                        continue
                    if self.is_picture_out_of_place(row, ref, key):
                        queued_ids.append(row.id)

        for row_id in queued_ids:
            self.queue.add(PICTURE_KINDS[model], row_id)
        if cleared_ids:
            logger.warning("%s %s lost their picture: they are left without it", model.__name__, cleared_ids)
            get_ws_hub().publish_change(WS_KINDS[model], cleared_ids, [])

    async def read_picture_batch(self, model: type[Entity], column_name: str, storage_name: str,
                                 after_ref: str) -> list[Entity]:
        # The next rows with a picture in a storage, by its path, with what its folder hangs from
        async with self.session_factory() as session:
            column = compare_by_bytes(session, getattr(model, column_name))
            statement = select(model).where(
                column.startswith(make_storage_prefix(storage_name), autoescape=True),
                column > after_ref,
            )
            statement = statement.order_by(column).limit(BATCH_SIZE)
            statement = self.placement_worker.add_picture_layout_options(statement, model)
            result = await session.scalars(statement)
            return list(result.all())

    def is_picture_out_of_place(self, row: Entity, ref: str, key: str) -> bool:
        # A placed picture is named by its sha1, so its name stays and only its folder may be another
        picture_name = PurePosixPath(key).stem
        return self.placement_worker.build_picture_target_ref(row, ref, picture_name) != ref

    async def clear_picture(self, model: type[Entity], column_name: str, row_id: int, ref: str) -> bool:
        # Only if the row still has that picture
        column = getattr(model, column_name)
        statement = update(model).where(model.id == row_id, column == ref).values({column: None})
        async with self.session_factory() as session:
            result = await session.execute(statement)
            await session.commit()
        return result.rowcount > 0

    # endregion

    # region Orphans

    async def trash_orphans(self, storage_names: list[str]) -> None:
        # A file of the layout no row holds goes to the trash when the pass before found it too, and no row holds it right
        # before: the placement worker moves a file before its row takes the new ref. What is out of the layout is left
        # alone, it may be someone's: a folder that only looks like one of the app, an album with its year say, is not
        # enough. The storage is read as it is listed, a batch of refs looked up at a time
        orphan_refs: set[str] = set()
        for storage_name in storage_names:
            refs: list[str] = []
            async for stored_file in self.file_service.backend(storage_name).iter_stored_files(""):
                if not self.is_layout_key(stored_file.key):
                    continue
                refs.append(self.file_service.make_ref(storage_name, stored_file.key))
                if len(refs) >= BATCH_SIZE:
                    orphan_refs.update(await self.find_unused_refs(refs))
                    refs = []
            if refs:
                orphan_refs.update(await self.find_unused_refs(refs))

        trashed_refs: set[str] = set()
        for ref in sorted(orphan_refs & self.orphan_refs):
            async with self.session_factory() as session:
                used = await self.placement_worker.is_ref_used(session, ref)
            if used:
                continue
            await self.file_service.trash(ref)
            trashed_refs.add(ref)
        if trashed_refs:
            logger.warning("Files no row holds went to the trash: %s", sorted(trashed_refs))
        self.orphan_refs = orphan_refs - trashed_refs

    def is_layout_key(self, key: str) -> bool:
        # A song file or a picture where the layout puts them, named as it names them
        return LAYOUT_KEY_PATTERN.fullmatch(key) is not None

    async def find_unused_refs(self, refs: list[str]) -> set[str]:
        # The ones of the refs no file column of any row holds
        queries = (
            select(Song.file).where(Song.file.in_(refs)),
            select(Song.cover).where(Song.cover.in_(refs)),
            select(Album.cover).where(Album.cover.in_(refs)),
            select(Artist.image).where(Artist.image.in_(refs)),
            select(Playlist.cover).where(Playlist.cover.in_(refs)),
        )
        unused_refs = set(refs)
        async with self.session_factory() as session:
            for query in queries:
                result = await session.scalars(query)
                unused_refs.difference_update(result.all())
        return unused_refs

    # endregion

    # region Staging and trash

    async def clean_staging(self) -> None:
        hours = await self.read_whole_number(TEMP_KEEP_KEY)
        if hours is None:
            return
        kept_refs = await self.find_staged_refs()
        removed = await self.file_service.backend(STAGING_STORAGE).cleanup(timedelta(hours=hours), kept_refs)
        if removed:
            logger.info("%s staged files no row used were removed", removed)

    async def find_staged_refs(self) -> set[str]:
        # The staged refs the rows hold: a song waiting to be placed, a picture not placed yet
        columns = (Song.file, Song.cover, Album.cover, Artist.image, Playlist.cover)
        staged_refs: set[str] = set()
        async with self.session_factory() as session:
            for column in columns:
                result = await session.scalars(select(column).where(type_coerce(column, String).like(STAGED_PICTURE_PATTERN)))
                staged_refs.update(result.all())
        return staged_refs

    async def empty_trashes(self) -> None:
        days = await self.read_whole_number(TRASH_KEEP_KEY)
        if days is None or days <= 0:
            return
        for storage_name, backend in self.file_service.backends.items():
            removed = await backend.empty_trash(timedelta(days=days))
            if removed:
                logger.info("%s files older than %s days left the trash of %s", removed, days, storage_name)

    # endregion


def make_storage_prefix(storage_name: str) -> str:
    # What every ref of a storage starts with
    return f"{storage_name}://"


def compare_by_bytes(session: AsyncSession, column: Any) -> ColumnElement[str]:
    # A ref column as plain text, compared byte by byte: the order the storages list in, so a batch of rows read by path
    # is a short stretch of the storage. MySQL compares by the collation of the column, which ignores case and accents
    text = type_coerce(column, String)
    if session.bind.dialect.name == "mysql":
        return text.collate("utf8mb4_bin")
    return text


@lru_cache
def get_cleaner_worker() -> CleanerWorker:
    # Worker wired to the session factories and the cached services
    return CleanerWorker(
        worker_session_factory,
        session_factory,
        get_file_service(),
        get_file_placement_worker(),
        get_change_queue(),
    )
