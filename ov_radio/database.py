from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ov_radio.config import get_settings
from ov_radio.workers.system.change_tracker import TrackedSession

engine = create_async_engine(get_settings().database_url)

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


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
