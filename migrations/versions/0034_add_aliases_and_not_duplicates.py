"""add aliases and not duplicates

Revision ID: 0034
Revises: 0033
"""
from alembic import op
import sqlalchemy as sa

from ov_radio.database.searchable_aliases import build_aliases_searchable


revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None

BATCH_SIZE = 500

# The tables that get their aliases now; genres had them already and only get the searchable variant
NEW_ALIAS_TABLES = ('artists', 'albums', 'songs')


def fill_empty_aliases(table_name: str) -> None:
    # The rows of before have no aliases
    table = sa.table(
        table_name,
        sa.column('aliases', sa.JSON()),
        sa.column('aliases_searchable', sa.Text()),
    )
    op.get_bind().execute(sa.update(table).values(aliases=[], aliases_searchable=''))


def fill_genre_aliases_searchable() -> None:
    # The genres of before get the searchable variant of their aliases, read in batches ordered by id
    connection = op.get_bind()
    table = sa.table(
        'genres',
        sa.column('id', sa.Integer()),
        sa.column('aliases', sa.JSON()),
        sa.column('aliases_searchable', sa.Text()),
    )
    last_id = 0
    while True:
        statement = sa.select(table.c.id, table.c.aliases)
        statement = statement.where(table.c.id > last_id)
        statement = statement.order_by(table.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).fetchall()
        if not rows:
            return
        for row in rows:
            update = sa.update(table)
            update = update.where(table.c.id == row.id)
            update = update.values(aliases_searchable=build_aliases_searchable(row.aliases))
            connection.execute(update)
        last_id = rows[-1].id


def upgrade() -> None:
    for table_name in NEW_ALIAS_TABLES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column('aliases', sa.JSON(), nullable=True))
            batch_op.add_column(sa.Column('aliases_searchable', sa.Text(), nullable=True))
        fill_empty_aliases(table_name)
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column('aliases', existing_type=sa.JSON(), nullable=False)
            batch_op.alter_column('aliases_searchable', existing_type=sa.Text(), nullable=False)

    with op.batch_alter_table('genres') as batch_op:
        batch_op.add_column(sa.Column('aliases_searchable', sa.Text(), nullable=True))
    fill_genre_aliases_searchable()
    with op.batch_alter_table('genres') as batch_op:
        batch_op.alter_column('aliases_searchable', existing_type=sa.Text(), nullable=False)

    op.create_table('not_duplicates',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('first_id', sa.Integer(), nullable=False),
    sa.Column('second_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('not_duplicates_primary')),
    sa.UniqueConstraint('kind', 'first_id', 'second_id', name=op.f('not_duplicates_kind_first_id_second_id_unique'))
    )
    op.create_index(op.f('not_duplicates_second_id_index'), 'not_duplicates', ['second_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('not_duplicates_second_id_index'), table_name='not_duplicates')
    op.drop_table('not_duplicates')
    with op.batch_alter_table('genres') as batch_op:
        batch_op.drop_column('aliases_searchable')
    for table_name in reversed(NEW_ALIAS_TABLES):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_column('aliases_searchable')
            batch_op.drop_column('aliases')
