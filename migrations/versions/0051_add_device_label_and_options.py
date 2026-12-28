"""devices with a label and options

Revision ID: 0051
Revises: 0050
"""
from alembic import op
import sqlalchemy as sa


revision = '0051'
down_revision = '0050'
branch_labels = None
depends_on = None

BATCH_SIZE = 500


def build_devices_table() -> sa.TableClause:
    return sa.table('devices',
                    sa.column('id', sa.Integer()),
                    sa.column('options', sa.JSON()),
                    sa.column('output_delay_ms', sa.Integer()))


# region Upgrade

def upgrade() -> None:
    with op.batch_alter_table('devices') as batch_op:
        batch_op.add_column(sa.Column('label', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('options', sa.JSON(), nullable=True))

    move_output_delays_into_options()

    with op.batch_alter_table('devices') as batch_op:
        batch_op.alter_column('options', existing_type=sa.JSON(), nullable=False)
        batch_op.drop_column('output_delay_ms')


def move_output_delays_into_options() -> None:
    # Every speaker gets its options, in batches ordered by id: the delay it had, or none; the JSON column has no default
    # of the server, so the rows are filled before it is not null
    connection = op.get_bind()
    devices = build_devices_table()
    last_id = 0
    while True:
        statement = sa.select(devices.c.id, devices.c.output_delay_ms)
        statement = statement.where(devices.c.id > last_id)
        statement = statement.order_by(devices.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            return
        for row in rows:
            options = {}
            if row.output_delay_ms is not None:
                options['output_delay_ms'] = row.output_delay_ms
            update = sa.update(devices)
            update = update.where(devices.c.id == row.id)
            update = update.values({'options': options})
            connection.execute(update)
        last_id = rows[-1].id

# endregion


# region Downgrade

def downgrade() -> None:
    with op.batch_alter_table('devices') as batch_op:
        batch_op.add_column(sa.Column('output_delay_ms', sa.Integer(), nullable=True))

    move_output_delays_into_column()

    with op.batch_alter_table('devices') as batch_op:
        batch_op.drop_column('label')
        batch_op.drop_column('options')


def move_output_delays_into_column() -> None:
    # The delay of each speaker goes back to its column, in batches ordered by id; the other options and the labels are lost
    connection = op.get_bind()
    devices = build_devices_table()
    last_id = 0
    while True:
        statement = sa.select(devices.c.id, devices.c.options)
        statement = statement.where(devices.c.id > last_id)
        statement = statement.order_by(devices.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            return
        for row in rows:
            if 'output_delay_ms' in row.options:
                update = sa.update(devices)
                update = update.where(devices.c.id == row.id)
                update = update.values({'output_delay_ms': row.options['output_delay_ms']})
                connection.execute(update)
        last_id = rows[-1].id

# endregion
