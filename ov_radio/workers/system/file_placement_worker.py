import logging
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from ov_radio.config import get_settings
from ov_radio.database import begin_immediate, worker_session_factory
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PathBuilder
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.models.album import Album
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import FileStatus, Song
from ov_radio.workers.system.change_queue import ChangeQueue, get_change_queue

logger = logging.getLogger(__name__)

# Statuses whose file the worker places
PLACEABLE_STATUSES = (FileStatus.PENDING, FileStatus.PLACED, FileStatus.ALTERED)


class FilePlacementWorker:
    # Puts every song file where PathBuilder says, moving it between keys and storages when needed

    def __init__(
        self,
        session_factory: async_sessionmaker,
        file_service: FileService,
        catalog_storage: str,
        queue: ChangeQueue,
        batch_size: int = 100,
    ) -> None:
        self.session_factory = session_factory
        self.file_service = file_service
        self.catalog_storage = catalog_storage
        self.queue = queue
        self.batch_size = batch_size

    def split_batches(self, ids: list[int]) -> list[list[int]]:
        # Id lists cut to batch_size, to keep every IN clause small
        batches: list[list[int]] = []
        for start in range(0, len(ids), self.batch_size):
            batches.append(ids[start:start + self.batch_size])
        return batches

    async def resolve_song_ids(self, session: AsyncSession, changes: set[tuple[str, int]]) -> set[int]:
        # Ids grouped by model name
        song_ids: set[int] = set()
        ids_by_model: dict[str, list[int]] = {}
        for model_name, entity_id in changes:
            if model_name == "Song":
                song_ids.add(entity_id)
                continue
            ids_by_model.setdefault(model_name, []).append(entity_id)

        # Link rows: the song of each row that still exists, deleted ones come in as ("Song", id)
        for batch in self.split_batches(ids_by_model.get("AlbumSong", [])):
            result = await session.scalars(select(AlbumSong.song_id).where(AlbumSong.id.in_(batch)))
            song_ids.update(result.all())
        for batch in self.split_batches(ids_by_model.get("ArtistSong", [])):
            result = await session.scalars(select(ArtistSong.song_id).where(ArtistSong.id.in_(batch)))
            song_ids.update(result.all())

        # Albums: songs whose primary album is one of them
        for batch in self.split_batches(ids_by_model.get("Album", [])):
            query = select(AlbumSong.song_id).where(AlbumSong.album_id.in_(batch), AlbumSong.is_primary.is_(True))
            result = await session.scalars(query)
            song_ids.update(result.all())

        # Artists: songs without album folder, plus songs on primary albums that hang from the artist folder
        for batch in self.split_batches(ids_by_model.get("Artist", [])):
            direct_query = select(ArtistSong.song_id).where(
                ArtistSong.artist_id.in_(batch),
                ArtistSong.is_primary.is_(True),
            )
            direct_result = await session.scalars(direct_query)
            song_ids.update(direct_result.all())

            album_query = (
                select(AlbumSong.song_id)
                .join(Album, Album.id == AlbumSong.album_id)
                .where(Album.artist_id.in_(batch), AlbumSong.is_primary.is_(True))
            )
            album_result = await session.scalars(album_query)
            song_ids.update(album_result.all())

        return song_ids

    async def place_song(self, song_id: int) -> None:
        # One song, its own session; the transaction holds the lock of the song from the read to the commit
        async with self.session_factory() as session:
            # Explicit transaction; SQLite locks the whole database first, the other databases lock the row below
            await session.begin()
            await begin_immediate(session)

            # Song with everything the layout needs, locked
            query = (
                select(Song)
                .where(Song.id == song_id)
                .with_for_update()
                .options(
                    selectinload(Song.album_songs).selectinload(AlbumSong.album).selectinload(Album.artist),
                    selectinload(Song.artist_songs).selectinload(ArtistSong.artist),
                    selectinload(Song.external_ids),
                )
            )
            song = await session.scalar(query)
            if song is None:
                return

            # Only songs with a file in a placeable status
            if song.file_status not in PLACEABLE_STATUSES or song.file is None:
                return

            # Where the file is and where it should be, the extension is kept
            current_ref = song.file
            _, current_key = self.file_service.split_ref(current_ref)
            extension = PurePosixPath(current_key).suffix.lower()
            try:
                target_key = PathBuilder.song_file(song, extension)
            except ValueError:
                logger.warning("Song %s has no primary album or artist, file not placed", song_id)
                return
            target_ref = self.file_service.make_ref(self.catalog_storage, target_key)

            # The target belongs to another file
            in_place = current_ref == target_ref
            if not in_place and await self.file_service.exists(target_ref):
                logger.warning("Target %s of song %s is taken by another file", target_ref, song_id)
                return

            # Tags, written where the file is now (a pending one is still in staging); an altered file is not touched.
            # A failure leaves the file as it was and the song for the next time.
            tagged = False
            if song.file_status != FileStatus.ALTERED:
                try:
                    await self.file_service.write_tags(current_ref, song)
                except Exception:
                    logger.exception("Writing the tags of song %s into %s failed", song_id, current_ref)
                    return
                tagged = True

            # Already in place; the tags changed the file, so its checksum is taken again
            if in_place:
                if tagged or song.file_status == FileStatus.PENDING:
                    song.md5, song.size = await self.file_service.checksum(target_ref)
                    song.file_status = FileStatus.PLACED
                    await session.commit()
                    get_ws_hub().publish_change("songs", [song_id], [])
                return

            # Transfer first, the database follows
            try:
                await self.file_service.transfer(current_ref, target_ref)
            except Exception:
                logger.exception("Transfer of song %s from %s to %s failed", song_id, current_ref, target_ref)
                return

            # Database update; a pending file or one without md5 gets its checksum
            try:
                was_pending = song.file_status == FileStatus.PENDING
                song.file = target_ref
                if tagged or was_pending or song.md5 is None:
                    song.md5, song.size = await self.file_service.checksum(target_ref)
                if was_pending:
                    song.file_status = FileStatus.PLACED
                await session.commit()
            except Exception:
                logger.exception("Database update of song %s failed, moving the file back", song_id)
                try:
                    await self.file_service.transfer(target_ref, current_ref)
                except Exception:
                    logger.exception("Moving song %s back from %s to %s failed", song_id, target_ref, current_ref)
            else:
                get_ws_hub().publish_change("songs", [song_id], [])

    async def is_ref_used(self, session: AsyncSession, ref: str) -> bool:
        # Any file column of any row holding the ref
        queries = (
            select(Song.id).where(Song.file == ref).limit(1),
            select(Song.id).where(Song.cover == ref).limit(1),
            select(Album.id).where(Album.cover == ref).limit(1),
            select(Artist.id).where(Artist.image == ref).limit(1),
        )
        for query in queries:
            if await session.scalar(query) is not None:
                return True
        return False

    async def trash_refs(self, refs: set[str]) -> None:
        # Old refs go to the trash of their storage, unless a row still uses them
        for ref in sorted(refs):
            try:
                async with self.session_factory() as session:
                    used = await self.is_ref_used(session, ref)
                if used:
                    continue
                await self.file_service.trash(ref)
            except Exception:
                logger.exception("Trashing %s failed", ref)

    async def process(self, changes: set[tuple[str, int]]) -> None:
        # Songs affected by the changes
        async with self.session_factory() as session:
            song_ids = await self.resolve_song_ids(session, changes)

        # In order, one failing song does not stop the rest
        for song_id in sorted(song_ids):
            try:
                await self.place_song(song_id)
            except Exception:
                logger.exception("Placing song %s failed", song_id)

    async def enqueue_pending(self) -> None:
        # Startup recovery: songs left PENDING by a previous run
        async with self.session_factory() as session:
            query = select(Song.id).where(Song.file_status == FileStatus.PENDING)
            result = await session.stream_scalars(query.execution_options(yield_per=self.batch_size))
            async for song_id in result:
                self.queue.add("Song", song_id)

    async def run(self) -> None:
        # Cancellation propagates from the waits
        await self.enqueue_pending()
        while True:
            await self.queue.wait()
            changes = self.queue.drain()
            trash_refs = self.queue.drain_trash()
            await self.process(changes)
            await self.trash_refs(trash_refs)


def make_file_placement_worker() -> FilePlacementWorker:
    # Worker wired to the plain session factory and the cached services
    return FilePlacementWorker(
        worker_session_factory,
        get_file_service(),
        get_settings().catalog_storage,
        get_change_queue(),
    )
