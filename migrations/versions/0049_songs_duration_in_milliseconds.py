"""songs duration with millisecond precision

Revision ID: 0049
Revises: 0048
"""
from alembic import op
import sqlalchemy as sa


revision = '0049'
down_revision = '0048'
branch_labels = None
depends_on = None

# The values of FileStatus, as the app numbers them
PLACED = 3
ALTERED = 4


def build_songs_table() -> sa.TableClause:
    return sa.table('songs',
                    sa.column('id', sa.Integer()),
                    sa.column('file', sa.String()),
                    sa.column('file_status', sa.SmallInteger()))


def upgrade() -> None:
    with op.batch_alter_table('songs') as batch_op:
        batch_op.alter_column('duration', existing_type=sa.Integer(), type_=sa.Double(), existing_nullable=True)

    # The durations the songs have are whole seconds: the placed songs with a file go to ALTERED, so at the start the
    # placement worker takes them and measures their duration again, to the millisecond
    songs = build_songs_table()
    statement = sa.update(songs)
    statement = statement.where(songs.c.file_status == PLACED)
    statement = statement.where(songs.c.file.is_not(None))
    statement = statement.values(file_status=ALTERED)
    op.get_bind().execute(statement)


def downgrade() -> None:
    with op.batch_alter_table('songs') as batch_op:
        batch_op.alter_column('duration', existing_type=sa.Double(), type_=sa.Integer(), existing_nullable=True)
