import asyncio
import logging
from functools import lru_cache
from pathlib import PurePosixPath

from sqlalchemy import Select, String, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.interfaces import LoaderOption

from ov_radio.config import get_settings
from ov_radio.database import begin_immediate, worker_session_factory
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.path_builder import PathBuilder
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.base import Entity
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import FileStatus, Song
from ov_radio.workers.system.change_queue import ChangeQueue, get_change_queue
from ov_radio.workers.system.change_tracker import (
    ALBUM_PICTURE,
    ARTIST_PICTURE,
    PLAYLIST_PICTURE,
    build_song_id_queries,
)

logger = logging.getLogger(__name__)

# How long the worker waits to try again after the database failed it
RETRY_SECONDS = 30

# Statuses whose file the worker places
PLACEABLE_STATUSES = (FileStatus.PENDING, FileStatus.PLACED, FileStatus.ALTERED)

# Storage where the modules stage their files, and the ref prefix of the staged pictures
STAGING_STORAGE = "temp"
STAGED_PICTURE_PATTERN = "temp://%"

# The kind the startup recovery queues a song with whose cover alone was left in staging: its file stays as it is
SONG_PICTURE = "SongPicture"

# The models with a picture, in the order their pictures are placed: the column of its ref, and the kind of the row in
# the messages of the websocket
PICTURE_COLUMNS = {
    Album: "cover",
    Artist: "image",
    Song: "cover",
    Playlist: "cover",
}
WS_KINDS = {
    Album: "albums",
    Artist: "artists",
    Song: "songs",
    Playlist: "playlists",
}


def build_song_layout_options() -> list[LoaderOption]:
    # What the path and the tags of a song hang from: its albums with their artists, its artists and its genres
    return [
        selectinload(Song.album_songs).selectinload(AlbumSong.album).selectinload(Album.album_artists).selectinload(AlbumArtist.artist),
        selectinload(Song.artist_songs).selectinload(ArtistSong.artist),
        selectinload(Song.genre_songs).selectinload(GenreSong.genre),
    ]


class FilePlacementWorker:
    # Puts every song file and every picture (the cover of an album, a song or a playlist, the image of an artist) where
    # PathBuilder says, moving it between keys and storages when needed. Staged files (temp) get their final name here;
    # placed pictures keep their sha1 name.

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
        # The songs of the changes, found as the tracker finds them when it marks them ALTERED
        song_ids, queries = build_song_id_queries(changes, self.batch_size)
        for query in queries:
            result = await session.scalars(query)
            song_ids.update(result.all())
        return song_ids

    async def resolve_picture_rows(
        self,
        session: AsyncSession,
        changes: set[tuple[str, int]],
        song_ids: set[int],
    ) -> dict[type[Entity], list[int]]:
        # The ids of the rows whose picture may have to move, by model. song_ids are the songs of the changes: the
        # folder of the cover of a song hangs from the one of its file
        ids_by_model: dict[str, list[int]] = {}
        for model_name, entity_id in changes:
            ids_by_model.setdefault(model_name, []).append(entity_id)

        # Changed rows that have a picture, the ones whose picture alone changed too
        changed_ids = {
            Album: ids_by_model.get("Album", []) + ids_by_model.get(ALBUM_PICTURE, []),
            Artist: ids_by_model.get("Artist", []) + ids_by_model.get(ARTIST_PICTURE, []),
            Song: sorted(song_ids) + ids_by_model.get(SONG_PICTURE, []),
            Playlist: ids_by_model.get("Playlist", []) + ids_by_model.get(PLAYLIST_PICTURE, []),
        }
        found_ids: dict[type[Entity], set[int]] = {}
        for model, ids in changed_ids.items():
            found_ids[model] = await self.find_ids_with_picture(session, model, ids)

        # Albums with a cover of the changed artists: their folder hangs from the first artist, the one of sort 0
        for batch in self.split_batches(ids_by_model.get("Artist", [])):
            query = (
                select(Album.id)
                .join(AlbumArtist, AlbumArtist.album_id == Album.id)
                .where(AlbumArtist.artist_id.in_(batch), AlbumArtist.sort == 0, Album.cover.is_not(None))
            )
            result = await session.scalars(query)
            found_ids[Album].update(result.all())

        rows: dict[type[Entity], list[int]] = {}
        for model, ids in found_ids.items():
            rows[model] = sorted(ids)
        return rows

    async def find_ids_with_picture(self, session: AsyncSession, model: type[Entity], ids: list[int]) -> set[int]:
        # The ones of the ids whose row has a picture
        column = getattr(model, PICTURE_COLUMNS[model])
        found: set[int] = set()
        for batch in self.split_batches(ids):
            query = select(model.id).where(model.id.in_(batch), column.is_not(None))
            result = await session.scalars(query)
            found.update(result.all())
        return found

    async def place_song(self, song_id: int, trash_refs: frozenset[str]) -> None:
        # One song, its own session; the transaction holds the lock of the song from the read to the commit. trash_refs
        # are the refs the rows gave up along with the changes
        async with self.session_factory() as session:
            # Explicit transaction; SQLite locks the whole database first, the other databases lock the row below
            await session.begin()
            await begin_immediate(session)

            # Song with everything the layout needs, locked
            query = select(Song).where(Song.id == song_id).with_for_update().options(*build_song_layout_options())
            song = await session.scalar(query)
            if song is None:
                return

            # Only songs with a file in a placeable status
            if song.file_status not in PLACEABLE_STATUSES or song.file is None:
                return

            # Where the file is and where it should be
            current_ref = song.file
            target_ref = self.build_song_target_ref(song)

            # The target belongs to another file, unless a row gave it up and no row holds it: then it is an old file on
            # its way to the trash, the one of a song downloaded again say, and it goes there before the new one takes its
            # place
            in_place = current_ref == target_ref
            replaces_old = False
            if not in_place and await self.file_service.exists(target_ref):
                if target_ref not in trash_refs or await self.is_ref_used(session, target_ref):
                    logger.warning("Target %s of song %s is taken by another file", target_ref, song_id)
                    return
                replaces_old = True

            # Tags, written where the file is now (a pending one is still in staging). A failure leaves the file as it was
            # and the song in its status, PENDING or ALTERED, for the next time
            try:
                await self.file_service.write_tags(current_ref, song)
            except Exception:
                logger.exception("Writing the tags of song %s into %s failed", song_id, current_ref)
                return

            # Already in place; the tags changed the file, so its checksum and its duration are taken again
            if in_place:
                song.md5, song.size = await self.file_service.checksum(target_ref)
                song.duration = await self.file_service.measure_duration(target_ref)
                song.file_status = FileStatus.PLACED
                await session.commit()
                get_ws_hub().publish_change("songs", [song_id], [])
                return

            # Transfer first, the database follows
            try:
                if replaces_old:
                    await self.file_service.trash(target_ref)
                await self.file_service.transfer(current_ref, target_ref)
            except Exception:
                logger.exception("Transfer of song %s from %s to %s failed", song_id, current_ref, target_ref)
                return

            # Database update; the tags changed the file, so its checksum and its duration are taken again
            try:
                song.file = target_ref
                song.md5, song.size = await self.file_service.checksum(target_ref)
                song.duration = await self.file_service.measure_duration(target_ref)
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

    def build_song_target_ref(self, song: Song) -> str:
        # Where the file of the song should be, with the extension it has; the relations of its path must be loaded
        _, current_key = self.file_service.split_ref(song.file)
        extension = PurePosixPath(current_key).suffix.lower()
        target_key = PathBuilder.song_file(song, extension)
        return self.file_service.make_ref(self.catalog_storage, target_key)

    def build_picture_query(self, model: type[Entity], row_id: int) -> Select:
        # The row locked, with what the folder of its picture hangs from
        query = select(model).where(model.id == row_id).with_for_update()
        return self.add_picture_layout_options(query, model)

    def add_picture_layout_options(self, query: Select, model: type[Entity]) -> Select:
        # What the folder of a picture hangs from: an album comes with its artists, the folder hangs from the first one;
        # a song with its albums and its artists, as for its file
        if model is Album:
            query = query.options(selectinload(Album.album_artists).selectinload(AlbumArtist.artist))
        if model is Song:
            albums = selectinload(Song.album_songs).selectinload(AlbumSong.album)
            query = query.options(
                albums.selectinload(Album.album_artists).selectinload(AlbumArtist.artist),
                selectinload(Song.artist_songs).selectinload(ArtistSong.artist),
            )
        return query

    def build_picture_target_ref(self, row: Entity, current_ref: str, picture_name: str) -> str:
        # Where the picture of the row should be, with the extension it has; the relations of its folder must be loaded
        _, current_key = self.file_service.split_ref(current_ref)
        extension = PurePosixPath(current_key).suffix.lower()
        target_key = PathBuilder.image_file(self.build_pictures_dir(row), picture_name, extension)
        return self.file_service.make_ref(self.catalog_storage, target_key)

    def get_picture_ref(self, row: Entity) -> str | None:
        # Ref column of the picture, by model
        return getattr(row, PICTURE_COLUMNS[type(row)])

    def set_picture_ref(self, row: Entity, ref: str) -> None:
        # Ref column of the picture, by model
        setattr(row, PICTURE_COLUMNS[type(row)], ref)

    def build_pictures_dir(self, row: Entity) -> str:
        # Images folder of the row, by model
        if isinstance(row, Album):
            return PathBuilder.album_images_dir(row)
        if isinstance(row, Song):
            return PathBuilder.song_images_dir(row)
        if isinstance(row, Playlist):
            return PathBuilder.playlist_images_dir(row)
        return PathBuilder.artist_images_dir(row)

    def build_kind(self, model: type[Entity]) -> str:
        # Kind of the row in the messages of the websocket
        return WS_KINDS[model]

    async def build_picture_name(self, ref: str) -> str:
        # Staged pictures are named by the sha1 of their content; a placed one already has that name
        name, key = self.file_service.split_ref(ref)
        if name == STAGING_STORAGE:
            return await self.file_service.compute_sha1(ref)
        return PurePosixPath(key).stem

    async def place_picture(self, model: type[Entity], row_id: int) -> None:
        # One picture, its own session; the transaction holds the lock of the row from the read to the commit
        async with self.session_factory() as session:
            # Explicit transaction; SQLite locks the whole database first, the other databases lock the row below
            await session.begin()
            await begin_immediate(session)

            row = await session.scalar(self.build_picture_query(model, row_id))
            if row is None:
                return

            # Only rows with a picture
            current_ref = self.get_picture_ref(row)
            if current_ref is None:
                return

            # Where the picture is and where it should be
            picture_name = await self.build_picture_name(current_ref)
            target_ref = self.build_picture_target_ref(row, current_ref, picture_name)

            # Already in place
            if current_ref == target_ref:
                return

            # The target has the same name, so it is the same picture: the row takes it and the current file goes
            if await self.file_service.exists(target_ref):
                self.set_picture_ref(row, target_ref)
                await session.commit()
                get_ws_hub().publish_change(self.build_kind(model), [row_id], [])
                try:
                    await self.file_service.remove(current_ref)
                except Exception:
                    logger.exception("Removing %s, a copy of the picture of %s %s, failed", current_ref, model.__name__, row_id)
                return

            # Transfer first, the database follows
            try:
                await self.file_service.transfer(current_ref, target_ref)
            except Exception:
                logger.exception("Transfer of the picture of %s %s from %s to %s failed", model.__name__, row_id, current_ref, target_ref)
                return

            # Database update; if it fails the file goes back
            try:
                self.set_picture_ref(row, target_ref)
                await session.commit()
            except Exception:
                logger.exception("Database update of the picture of %s %s failed, moving the file back", model.__name__, row_id)
                try:
                    await self.file_service.transfer(target_ref, current_ref)
                except Exception:
                    logger.exception("Moving the picture of %s %s back from %s to %s failed", model.__name__, row_id, target_ref, current_ref)
                return

            get_ws_hub().publish_change(self.build_kind(model), [row_id], [])

    async def is_ref_used(self, session: AsyncSession, ref: str) -> bool:
        # Any file column of any row holding the ref
        queries = (
            select(Song.id).where(Song.file == ref).limit(1),
            select(Song.id).where(Song.cover == ref).limit(1),
            select(Album.id).where(Album.cover == ref).limit(1),
            select(Artist.id).where(Artist.image == ref).limit(1),
            select(Playlist.id).where(Playlist.cover == ref).limit(1),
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

    async def process(self, changes: set[tuple[str, int]], trash_refs: frozenset[str] = frozenset()) -> None:
        # Songs and pictures affected by the changes; trash_refs, the refs given up with them, may be replaced in place
        async with self.session_factory() as session:
            song_ids = await self.resolve_song_ids(session, changes)
            picture_rows = await self.resolve_picture_rows(session, changes, song_ids)

        # In order, one failing song does not stop the rest
        for song_id in sorted(song_ids):
            try:
                await self.place_song(song_id, trash_refs)
            except Exception:
                logger.exception("Placing song %s failed", song_id)

        # Pictures after the songs, whose tags read the covers where they are; one failing does not stop the rest
        for model, row_ids in picture_rows.items():
            for row_id in row_ids:
                try:
                    await self.place_picture(model, row_id)
                except Exception:
                    logger.exception("Placing the picture of %s %s failed", model.__name__, row_id)

    async def enqueue_query(self, session: AsyncSession, query: Select, model_name: str) -> int:
        # Ids of the query into the queue, streamed by batches; returns how many
        queued: int = 0
        result = await session.stream_scalars(query.execution_options(yield_per=self.batch_size))
        async for entity_id in result:
            self.queue.add(model_name, entity_id)
            queued += 1
        return queued

    async def enqueue_pending(self) -> None:
        # Startup recovery: songs left PENDING or ALTERED and pictures left in staging by a previous run
        async with self.session_factory() as session:
            song_query = select(Song.id).where(Song.file_status.in_((FileStatus.PENDING, FileStatus.ALTERED)))
            await self.enqueue_query(session, song_query, "Song")

            album_query = select(Album.id).where(type_coerce(Album.cover, String).like(STAGED_PICTURE_PATTERN))
            await self.enqueue_query(session, album_query, ALBUM_PICTURE)

            artist_query = select(Artist.id).where(type_coerce(Artist.image, String).like(STAGED_PICTURE_PATTERN))
            await self.enqueue_query(session, artist_query, ARTIST_PICTURE)

            cover_query = select(Song.id).where(type_coerce(Song.cover, String).like(STAGED_PICTURE_PATTERN))
            await self.enqueue_query(session, cover_query, SONG_PICTURE)

            playlist_query = select(Playlist.id).where(type_coerce(Playlist.cover, String).like(STAGED_PICTURE_PATTERN))
            await self.enqueue_query(session, playlist_query, PLAYLIST_PICTURE)

    async def enqueue_placed(self) -> int:
        # Every song in the catalog to have its file written again: tags, cover and path. The ALTERED ones are already on
        # their way
        async with self.session_factory() as session:
            query = select(Song.id).where(Song.file_status == FileStatus.PLACED, Song.file.is_not(None))
            return await self.enqueue_query(session, query, "Song")

    async def enqueue_pending_or_retry(self) -> None:
        # The worker does not start until it knows what a previous run left; while the database does not answer it tries
        # again
        while True:
            try:
                await self.enqueue_pending()
                return
            except Exception:
                logger.exception("Looking for the files a previous run left failed, trying again in %s s", RETRY_SECONDS)
            await asyncio.sleep(RETRY_SECONDS)

    def requeue(self, changes: set[tuple[str, int]], trash_refs: set[str]) -> None:
        # What a failed round took goes back, for the next one
        for model_name, entity_id in changes:
            self.queue.add(model_name, entity_id)
        for ref in trash_refs:
            self.queue.add_trash(ref)

    async def run(self) -> None:
        # Cancellation propagates from the waits. A failure of the database does not end the worker: what the round took
        # goes back to the queue and it tries again in a while; a song or a picture that fails alone is left for its next
        # change, or for the next start when it stays PENDING or ALTERED
        await self.enqueue_pending_or_retry()
        while True:
            await self.queue.wait()
            changes = self.queue.drain()
            trash_refs = self.queue.drain_trash()
            try:
                await self.process(changes, frozenset(trash_refs))
                await self.trash_refs(trash_refs)
            except Exception:
                logger.exception("Placing the files of %s changes failed, trying again in %s s", len(changes), RETRY_SECONDS)
                self.requeue(changes, trash_refs)
                await asyncio.sleep(RETRY_SECONDS)


@lru_cache
def get_file_placement_worker() -> FilePlacementWorker:
    # Worker wired to the plain session factory and the cached services
    return FilePlacementWorker(
        worker_session_factory,
        get_file_service(),
        get_settings().catalog_storage,
        get_change_queue(),
    )
