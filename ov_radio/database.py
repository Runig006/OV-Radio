from collections.abc import AsyncIterator

from sqlalchemy import event, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url

from ov_radio.config import get_settings
from ov_radio.models.save_lock import SaveLock
from ov_radio.workers.system.change_tracker import TrackedSession


def build_engine_options(database_url: str) -> dict:
    # Outside SQLite every statement sees what is committed: a save that waited for its lock must see the rows the
    # save before it wrote, and REPEATABLE READ (the default of MariaDB) would keep the snapshot of its first read
    if make_url(database_url).get_backend_name() == "sqlite":
        return {}
    return {
        "isolation_level": "READ COMMITTED",
    }


engine = create_async_engine(get_settings().database_url, **build_engine_options(get_settings().database_url))

# The names whose row in save_locks is known to exist
known_save_locks: set[str] = set()

# API sessions are tracked: their commits feed the change queue
session_factory = async_sessionmaker(engine, expire_on_commit=False, sync_session_class=TrackedSession)

# Worker sessions are plain: the worker's own commits must not feed the queue
worker_session_factory = async_sessionmaker(engine, expire_on_commit=False)


def enable_sqlite_foreign_keys(connection, connection_record) -> None:
    # SQLite ignores ON DELETE unless every connection turns foreign keys on
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


if engine.dialect.name == "sqlite":
    event.listen(engine.sync_engine, "connect", enable_sqlite_foreign_keys)


async def begin_immediate(session: AsyncSession) -> None:
    # SQLite has no row locks: SELECT ... FOR UPDATE is silently dropped, so the lock is taken on the whole
    # database with BEGIN IMMEDIATE, run as the first statement of the transaction. It is sent through this
    # session's own connection (not an engine event), so sessions that never call it behave as before.
    # A transaction that already wrote holds the write lock, and BEGIN would fail inside it.
    if session.bind.dialect.name != "sqlite":
        return

    connection = await session.connection()
    raw_connection = await connection.get_raw_connection()
    if raw_connection.driver_connection.in_transaction:
        return
    await connection.exec_driver_sql("BEGIN IMMEDIATE")


async def lock_for_save(session: AsyncSession, name: str) -> None:
    # Two saves of the same table one after the other, from the read that looks for existing rows to the commit.
    # SQLite locks the whole database; elsewhere the save holds the row of the table in save_locks
    if session.bind.dialect.name == "sqlite":
        await begin_immediate(session)
        return

    if name not in known_save_locks:
        await create_save_lock(name)
        known_save_locks.add(name)
    statement = select(SaveLock.name)
    statement = statement.where(SaveLock.name == name)
    statement = statement.with_for_update()
    await session.scalar(statement)


async def create_save_lock(name: str) -> None:
    # In a transaction of its own and before any lock: a locking read of a missing row would hold its gap and block the
    # insert. Another process may insert it first
    async with engine.begin() as connection:
        found = await connection.scalar(select(SaveLock.name).where(SaveLock.name == name))
        if found is not None:
            return
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(SaveLock).values(name=name))
    except IntegrityError:
        pass


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
