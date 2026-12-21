from sqlalchemy import Select, event, inspect, select, update
from sqlalchemy.orm import Session, SessionTransaction

from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre import Genre
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import FileStatus, Song
from ov_radio.workers.system.change_queue import get_change_queue

# Key of session.info holding the changes of the open transaction
CHANGES_KEY = "ov_radio_changes"

# Key of session.info holding the old file refs of the open transaction
TRASH_KEY = "ov_radio_trash_refs"

# Ids in one IN clause of the queries that find the songs of the changes
BATCH_SIZE = 100

# Entities whose changes can make a song file or a picture old
TRACKED_MODELS = (Song, Artist, Album, Genre, AlbumSong, ArtistSong, AlbumArtist, GenreSong, Playlist)

# The columns that go into the tags or the path of song files, or into the path of the picture of a playlist. A change
# of another one (the comments of the modules, an expiry, the sources of a playlist) leaves the files as they are; a
# link row has none of its own, any change of it counts
FILE_ATTRIBUTES = {
    Song: ("title", "info_hint", "replaygain_track_gain", "file", "cover"),
    Album: ("name", "year"),
    Artist: ("name",),
    Genre: ("name",),
    Playlist: ("name",),
}

# The columns of the picture of a row: their change moves the picture; the songs that show an album cover follow it in
# build_song_id_queries, an artist image or a playlist cover leaves the songs alone
PICTURE_ATTRIBUTES = {
    Album: ("cover",),
    Artist: ("image",),
    Playlist: ("cover",),
}

# The kinds a change of only the picture is recorded with, in place of the model name
ALBUM_PICTURE = "AlbumPicture"
ARTIST_PICTURE = "ArtistPicture"
PLAYLIST_PICTURE = "PlaylistPicture"
PICTURE_KINDS = {
    Album: ALBUM_PICTURE,
    Artist: ARTIST_PICTURE,
    Playlist: PLAYLIST_PICTURE,
}

# Columns holding a file ref, by model
FILE_COLUMNS = {
    Song: ("file", "cover"),
    Album: ("cover",),
    Artist: ("image",),
    Playlist: ("cover",),
}


class TrackedSession(Session):
    # Session whose commits are reported to the change queue by the listeners below
    pass


def split_batches(ids: list[int], batch_size: int) -> list[list[int]]:
    # Id lists cut to batch_size, to keep every IN clause small
    batches: list[list[int]] = []
    for start in range(0, len(ids), batch_size):
        batches.append(ids[start:start + batch_size])
    return batches


def build_song_id_queries(changes: set[tuple[str, int]], batch_size: int) -> tuple[set[int], list[Select]]:
    # The songs whose files the changes make old: the ids given as songs, and the queries that find the rest. The cover
    # of an album finds the songs that show it, the image of an artist finds none
    song_ids: set[int] = set()
    ids_by_model: dict[str, list[int]] = {}
    for model_name, entity_id in changes:
        if model_name == "Song":
            song_ids.add(entity_id)
            continue
        ids_by_model.setdefault(model_name, []).append(entity_id)

    queries: list[Select] = []
    # Link rows: the song of each row that still exists, deleted ones come in as ("Song", id)
    for batch in split_batches(ids_by_model.get("AlbumSong", []), batch_size):
        queries.append(select(AlbumSong.song_id).where(AlbumSong.id.in_(batch)))
    for batch in split_batches(ids_by_model.get("ArtistSong", []), batch_size):
        queries.append(select(ArtistSong.song_id).where(ArtistSong.id.in_(batch)))
    for batch in split_batches(ids_by_model.get("GenreSong", []), batch_size):
        queries.append(select(GenreSong.song_id).where(GenreSong.id.in_(batch)))

    # Albums: songs whose primary album is one of them
    for batch in split_batches(ids_by_model.get("Album", []), batch_size):
        queries.append(select(AlbumSong.song_id).where(AlbumSong.album_id.in_(batch), AlbumSong.is_primary.is_(True)))

    # Album covers: the primary songs of the album that have no cover of their own, they show the one of the album
    for batch in split_batches(ids_by_model.get(ALBUM_PICTURE, []), batch_size):
        cover_query = (
            select(AlbumSong.song_id)
            .join(Song, Song.id == AlbumSong.song_id)
            .where(AlbumSong.album_id.in_(batch), AlbumSong.is_primary.is_(True), Song.cover.is_(None))
        )
        queries.append(cover_query)

    # Genres: songs with the genre, their tags name it
    for batch in split_batches(ids_by_model.get("Genre", []), batch_size):
        queries.append(select(GenreSong.song_id).where(GenreSong.genre_id.in_(batch)))

    # Artists: songs without album folder, plus songs on primary albums the artist is credited on: their tags name it
    for batch in split_batches(ids_by_model.get("Artist", []), batch_size):
        queries.append(select(ArtistSong.song_id).where(ArtistSong.artist_id.in_(batch), ArtistSong.is_primary.is_(True)))
        album_query = (
            select(AlbumSong.song_id)
            .join(AlbumArtist, AlbumArtist.album_id == AlbumSong.album_id)
            .where(AlbumArtist.artist_id.in_(batch), AlbumSong.is_primary.is_(True))
        )
        queries.append(album_query)
    return song_ids, queries


def has_changed(entity: object, attributes: tuple[str, ...]) -> bool:
    state = inspect(entity)
    for name in attributes:
        if state.attrs[name].history.has_changes():
            return True
    return False


def is_file_change(entity: object) -> bool:
    # A song set ALTERED asks for its placement: a download again cut short, say
    if isinstance(entity, Song) and FileStatus.ALTERED in inspect(entity).attrs["file_status"].history.added:
        return True
    attributes = FILE_ATTRIBUTES.get(type(entity))
    if attributes is None:
        return True
    return has_changed(entity, attributes)


def record_change(changes: set[tuple[str, int]], entity: object, is_whole_row: bool) -> None:
    # Tracked entities only. A new or deleted row counts whole; a changed one only by the columns of FILE_ATTRIBUTES, or
    # as a picture by the ones of PICTURE_ATTRIBUTES. AlbumSong, ArtistSong and GenreSong also record their song,
    # and AlbumArtist its album, directly, because a deleted link row cannot be looked up afterwards
    if not isinstance(entity, TRACKED_MODELS):
        return

    model = type(entity)
    if not is_whole_row and not is_file_change(entity):
        if model in PICTURE_ATTRIBUTES and has_changed(entity, PICTURE_ATTRIBUTES[model]):
            changes.add((PICTURE_KINDS[model], entity.id))
        return

    changes.add((model.__name__, entity.id))
    if isinstance(entity, (AlbumSong, ArtistSong, GenreSong)):
        changes.add(("Song", entity.song_id))
    if isinstance(entity, AlbumArtist):
        changes.add(("Album", entity.album_id))


def record_old_refs(trash_refs: set[str], entity: object, deleted: bool) -> None:
    # A changed ref column gives up its previous value, a deleted row gives up its current one
    if type(entity) not in FILE_COLUMNS:
        return

    for column in FILE_COLUMNS[type(entity)]:
        if deleted:
            values = [getattr(entity, column)]
        else:
            values = inspect(entity).attrs[column].history.deleted
        for value in values:
            if value is not None:
                trash_refs.add(value)


def track_flush(session: Session, flush_context: object) -> None:
    # Ids of new objects exist only after the flush, so this runs in after_flush
    changes: set[tuple[str, int]] = session.info.setdefault(CHANGES_KEY, set())
    trash_refs: set[str] = session.info.setdefault(TRASH_KEY, set())

    for entity in session.new:
        record_change(changes, entity, True)

    for entity in session.dirty:
        if session.is_modified(entity):
            record_change(changes, entity, False)
            record_old_refs(trash_refs, entity, False)

    for entity in session.deleted:
        record_change(changes, entity, True)
        record_old_refs(trash_refs, entity, True)


def mark_altered_songs(session: Session) -> None:
    # Before the commit and inside its transaction: the placed songs whose files the changes make old become ALTERED, so
    # the change outlives the queue, which lives in memory. A savepoint waits for the commit of the whole transaction
    if session.in_nested_transaction():
        return
    session.flush()
    changes: set[tuple[str, int]] = session.info.get(CHANGES_KEY, set())
    if not changes:
        return

    song_ids, queries = build_song_id_queries(changes, BATCH_SIZE)
    for query in queries:
        song_ids.update(session.scalars(query).all())
    for batch in split_batches(sorted(song_ids), BATCH_SIZE):
        statement = (
            update(Song)
            .where(Song.id.in_(batch), Song.file_status == FileStatus.PLACED, Song.file.is_not(None))
            .values(file_status=FileStatus.ALTERED)
            .execution_options(synchronize_session="fetch")
        )
        session.execute(statement)


def publish_changes(session: Session) -> None:
    # The transaction is committed: hand the changes to the queue
    changes: set[tuple[str, int]] = session.info.pop(CHANGES_KEY, set())
    queue = get_change_queue()
    for model_name, entity_id in changes:
        queue.add(model_name, entity_id)

    trash_refs: set[str] = session.info.pop(TRASH_KEY, set())
    for ref in trash_refs:
        queue.add_trash(ref)


def discard_changes(session: Session) -> None:
    # The transaction is rolled back: nothing happened
    session.info.pop(CHANGES_KEY, None)
    session.info.pop(TRASH_KEY, None)


def discard_soft_changes(session: Session, previous_transaction: SessionTransaction) -> None:
    # A savepoint rollback keeps what the outer transaction recorded, extra entries are harmless
    if previous_transaction.parent is None:
        discard_changes(session)


event.listen(TrackedSession, "after_flush", track_flush)
event.listen(TrackedSession, "before_commit", mark_altered_songs)
event.listen(TrackedSession, "after_commit", publish_changes)
event.listen(TrackedSession, "after_rollback", discard_changes)
event.listen(TrackedSession, "after_soft_rollback", discard_soft_changes)
