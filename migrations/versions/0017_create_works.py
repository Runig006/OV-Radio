"""create works

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa


revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('works',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('type', sa.SmallInteger(), nullable=False),
    sa.Column('playlist_id', sa.Integer(), nullable=True),
    sa.Column('source_id', sa.String(length=36), nullable=True),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('run_at', sa.DateTime(), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['playlist_id'], ['playlists.id'], name=op.f('works_playlist_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('works_primary'))
    )
    op.create_index(op.f('works_playlist_id_index'), 'works', ['playlist_id'], unique=False)
    op.create_index(op.f('works_run_at_index'), 'works', ['run_at'], unique=False)

    with op.batch_alter_table('songs') as batch_op:
        batch_op.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        batch_op.drop_column('info_retry_at')


def downgrade() -> None:
    with op.batch_alter_table('songs') as batch_op:
        batch_op.add_column(sa.Column('info_retry_at', sa.DateTime(), nullable=True))
        batch_op.drop_column('deleted_at')

    op.drop_index(op.f('works_run_at_index'), table_name='works')
    op.drop_index(op.f('works_playlist_id_index'), table_name='works')
    op.drop_table('works')
