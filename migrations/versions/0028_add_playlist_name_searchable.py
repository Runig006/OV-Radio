"""add playlist name searchable

Revision ID: 0028
Revises: 0027
"""
from alembic import op
import sqlalchemy as sa

from ov_radio.casts.searchable import fold_for_search


revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None

BATCH_SIZE = 500


def fill_name_searchable() -> None:
    # The playlists of before get the searchable variant of their name, read in batches ordered by id
    connection = op.get_bind()
    table = sa.table(
        'playlists',
        sa.column('id', sa.Integer()),
        sa.column('name', sa.String()),
        sa.column('name_searchable', sa.String()),
    )
    last_id = 0
    while True:
        statement = sa.select(table.c.id, table.c.name)
        statement = statement.where(table.c.id > last_id)
        statement = statement.order_by(table.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).fetchall()
        if not rows:
            return
        for row in rows:
            update = sa.update(table)
            update = update.where(table.c.id == row.id)
            update = update.values(name_searchable=fold_for_search(row.name))
            connection.execute(update)
        last_id = rows[-1].id


def upgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.add_column(sa.Column('name_searchable', sa.String(length=255), nullable=True))
    fill_name_searchable()
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.alter_column('name_searchable', existing_type=sa.String(length=255), nullable=False)
    op.create_index(op.f('playlists_name_searchable_index'), 'playlists', ['name_searchable'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('playlists_name_searchable_index'), table_name='playlists')
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.drop_column('name_searchable')
