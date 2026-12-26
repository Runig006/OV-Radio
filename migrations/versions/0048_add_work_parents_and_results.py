"""works with parents and results

Revision ID: 0048
Revises: 0047
"""
from datetime import datetime, timezone
from typing import Any

from alembic import op
import sqlalchemy as sa


revision = '0048'
down_revision = '0047'
branch_labels = None
depends_on = None

BATCH_SIZE = 500

# The types of the works, as the app numbers them
SYNC_SOURCE = 1
DOWNLOAD = 2
META = 3
SONG_DOWNLOAD = 4
SUGGEST = 5
FIND_SONG = 6
IMPORT = 7
RADIO_SOURCE = 8
ADD_DISCOVER = 9

# The origin of the songs of a single download
SINGLE_DOWNLOAD_ORIGIN = 3


def build_works_table() -> sa.TableClause:
    return sa.table('works',
                    sa.column('id', sa.Integer()),
                    sa.column('type', sa.SmallInteger()),
                    sa.column('parent_id', sa.Integer()),
                    sa.column('playlist_id', sa.Integer()),
                    sa.column('radio_id', sa.Integer()),
                    sa.column('user_id', sa.Integer()),
                    sa.column('payload', sa.JSON()),
                    sa.column('run_at', sa.DateTime()),
                    sa.column('ended_at', sa.DateTime()))


def build_source(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        'type': payload['type'],
        'ref': payload['ref'],
        'options': {},
    }


# region Upgrade

def upgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.add_column(sa.Column('parent_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('key', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('ended_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('result', sa.JSON(), nullable=True))
        batch_op.alter_column('run_at', existing_type=sa.DateTime(), nullable=True)
        batch_op.create_index(op.f('works_parent_id_index'), ['parent_id'], unique=False)
        batch_op.create_index(op.f('works_type_ended_at_index'), ['type', 'ended_at'], unique=False)
        batch_op.create_foreign_key(op.f('works_parent_id_foreign'), 'works', ['parent_id'], ['id'], ondelete='CASCADE')

    move_context_into_payloads()

    with op.batch_alter_table('works') as batch_op:
        batch_op.drop_constraint(op.f('works_playlist_id_foreign'), type_='foreignkey')
        batch_op.drop_constraint(op.f('works_radio_id_foreign'), type_='foreignkey')
        batch_op.drop_constraint(op.f('works_user_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('works_playlist_id_index'))
        batch_op.drop_index(op.f('works_radio_id_index'))
        batch_op.drop_index(op.f('works_user_id_index'))
        batch_op.drop_column('playlist_id')
        batch_op.drop_column('radio_id')
        batch_op.drop_column('user_id')


def move_context_into_payloads() -> None:
    # The context of a work goes from its columns into its payload, the only place it lives now, in batches ordered by
    # id. A download of the source of a radio becomes the load of that source; a single download and a download of songs
    # become an import, which downloads and then runs meta. The suggests and finds of a discover, and the downloads it
    # found, are dropped: the radio discovers again
    connection = op.get_bind()
    works = build_works_table()
    last_id = 0
    while True:
        statement = sa.select(works.c.id, works.c.type, works.c.playlist_id, works.c.radio_id, works.c.user_id,
                              works.c.payload)
        statement = statement.where(works.c.id > last_id)
        statement = statement.order_by(works.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            return
        dropped_ids = []
        for row in rows:
            values = build_new_work_values(row)
            if values is None:
                dropped_ids.append(row.id)
                continue
            update = sa.update(works)
            update = update.where(works.c.id == row.id)
            update = update.values(values)
            connection.execute(update)
        if dropped_ids:
            connection.execute(sa.delete(works).where(works.c.id.in_(dropped_ids)))
        last_id = rows[-1].id


def build_new_work_values(row: sa.Row) -> dict[str, Any] | None:
    # The type and the payload of the work now; None drops it
    payload = dict(row.payload or {})
    if row.type == SYNC_SOURCE:
        payload['playlist_id'] = row.playlist_id
        payload['account_user_id'] = row.user_id
        return {
            'type': SYNC_SOURCE,
            'payload': payload,
        }
    if row.type == DOWNLOAD and 'target' in payload:
        return None
    if row.type == DOWNLOAD and row.radio_id is not None:
        return {
            'type': RADIO_SOURCE,
            'payload': {
                'radio_id': row.radio_id,
                'source': build_source(payload),
                'account_user_id': row.user_id,
            },
        }
    if row.type == DOWNLOAD:
        return {
            'type': IMPORT,
            'payload': {
                'source': build_source(payload),
                'hint': payload.get('hint'),
                'origin': SINGLE_DOWNLOAD_ORIGIN,
                'account_user_id': row.user_id,
            },
        }
    if row.type == SONG_DOWNLOAD:
        return {
            'type': IMPORT,
            'payload': {
                'song_ids': payload['song_ids'],
                'account_user_id': row.user_id,
            },
        }
    if row.type == META:
        return {
            'type': META,
            'payload': payload,
        }
    return None

# endregion


# region Downgrade

def downgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.add_column(sa.Column('playlist_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('radio_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))

    move_context_into_columns()

    with op.batch_alter_table('works') as batch_op:
        batch_op.drop_constraint(op.f('works_parent_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('works_parent_id_index'))
        batch_op.drop_index(op.f('works_type_ended_at_index'))
        batch_op.drop_column('parent_id')
        batch_op.drop_column('key')
        batch_op.drop_column('ended_at')
        batch_op.drop_column('result')
        batch_op.alter_column('run_at', existing_type=sa.DateTime(), nullable=False)
        batch_op.create_index(op.f('works_playlist_id_index'), ['playlist_id'], unique=False)
        batch_op.create_index(op.f('works_radio_id_index'), ['radio_id'], unique=False)
        batch_op.create_index(op.f('works_user_id_index'), ['user_id'], unique=False)
        batch_op.create_foreign_key(op.f('works_playlist_id_foreign'), 'playlists', ['playlist_id'], ['id'],
                                    ondelete='CASCADE')
        batch_op.create_foreign_key(op.f('works_radio_id_foreign'), 'radios', ['radio_id'], ['id'], ondelete='CASCADE')
        batch_op.create_foreign_key(op.f('works_user_id_foreign'), 'users', ['user_id'], ['id'], ondelete='SET NULL')


def move_context_into_columns() -> None:
    # Back to the old pipeline: the works that ended and the children of a parent go, and so do the discovers, which it
    # cannot resume. Every other work gets its context back in its columns, a waiting parent starting over now; the ones
    # whose playlist or radio is gone go, and a user that is gone is none
    connection = op.get_bind()
    works = build_works_table()
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    connection.execute(sa.delete(works).where(works.c.ended_at.is_not(None)))
    connection.execute(sa.delete(works).where(works.c.parent_id.is_not(None)))
    connection.execute(sa.delete(works).where(works.c.type.in_([ADD_DISCOVER, SUGGEST, FIND_SONG])))
    last_id = 0
    while True:
        statement = sa.select(works.c.id, works.c.type, works.c.payload, works.c.run_at)
        statement = statement.where(works.c.id > last_id)
        statement = statement.order_by(works.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            break
        for row in rows:
            update = sa.update(works)
            update = update.where(works.c.id == row.id)
            update = update.values(build_old_work_values(row, started_at))
            connection.execute(update)
        last_id = rows[-1].id

    playlists = sa.table('playlists', sa.column('id', sa.Integer()))
    radios = sa.table('radios', sa.column('id', sa.Integer()))
    users = sa.table('users', sa.column('id', sa.Integer()))
    statement = sa.delete(works)
    statement = statement.where(works.c.playlist_id.is_not(None))
    statement = statement.where(works.c.playlist_id.not_in(sa.select(playlists.c.id)))
    connection.execute(statement)
    statement = sa.delete(works)
    statement = statement.where(works.c.radio_id.is_not(None))
    statement = statement.where(works.c.radio_id.not_in(sa.select(radios.c.id)))
    connection.execute(statement)
    statement = sa.update(works)
    statement = statement.where(works.c.user_id.is_not(None))
    statement = statement.where(works.c.user_id.not_in(sa.select(users.c.id)))
    statement = statement.values(user_id=None)
    connection.execute(statement)


def build_old_work_values(row: sa.Row, started_at: datetime) -> dict[str, Any]:
    payload = dict(row.payload or {})
    values = {
        'type': row.type,
        'payload': payload,
        'user_id': payload.get('account_user_id'),
        'run_at': row.run_at,
    }
    if row.run_at is None:
        values['run_at'] = started_at
    if row.type == SYNC_SOURCE:
        values['playlist_id'] = payload.get('playlist_id')
        values['payload'] = {}
    elif row.type == RADIO_SOURCE:
        values['type'] = DOWNLOAD
        values['radio_id'] = payload['radio_id']
        values['payload'] = {
            'type': payload['source']['type'],
            'ref': payload['source']['ref'],
            'radio_id': payload['radio_id'],
        }
    elif row.type in (IMPORT, DOWNLOAD) and payload.get('source') is not None:
        values['type'] = DOWNLOAD
        values['payload'] = {
            'type': payload['source']['type'],
            'ref': payload['source']['ref'],
        }
        if payload.get('hint') is not None:
            values['payload']['hint'] = payload['hint']
    elif row.type in (IMPORT, SONG_DOWNLOAD):
        values['type'] = SONG_DOWNLOAD
        values['payload'] = {
            'song_ids': payload['song_ids'],
        }
    else:
        values['user_id'] = None
        values['payload'] = {
            'song_ids': payload['song_ids'],
            'modules': payload.get('modules', []),
        }
    return values

# endregion
