from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, SessionTransaction

from ov_radio.models.album import Album
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import Song
from ov_radio.workers.system.change_queue import get_change_queue

# Key of session.info holding the changes of the open transaction
CHANGES_KEY = "ov_radio_changes"

# Key of session.info holding the old file refs of the open transaction
TRASH_KEY = "ov_radio_trash_refs"

# Entities whose changes can move a song file
TRACKED_MODELS = (Song, Artist, Album, AlbumSong, ArtistSong, AlbumArtist)

# Columns holding a file ref, by model
FILE_COLUMNS = {
    Song: ("file", "cover"),
    Album: ("cover",),
    Artist: ("image",),
}


class TrackedSession(Session):
    # Session whose commits are reported to the change queue by the listeners below
    pass


def record_change(changes: set[tuple[str, int]], entity: object) -> None:
    # Tracked entities only; AlbumSong and ArtistSong also record their song, and AlbumArtist its album, directly,
    # because a deleted link row cannot be looked up afterwards
    if not isinstance(entity, TRACKED_MODELS):
        return

    changes.add((type(entity).__name__, entity.id))
    if isinstance(entity, (AlbumSong, ArtistSong)):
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
        record_change(changes, entity)

    for entity in session.dirty:
        if session.is_modified(entity):
            record_change(changes, entity)
            record_old_refs(trash_refs, entity, False)

    for entity in session.deleted:
        record_change(changes, entity)
        record_old_refs(trash_refs, entity, True)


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
event.listen(TrackedSession, "after_commit", publish_changes)
event.listen(TrackedSession, "after_rollback", discard_changes)
event.listen(TrackedSession, "after_soft_rollback", discard_soft_changes)
