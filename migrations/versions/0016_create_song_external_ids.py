"""create song_external_ids

Revision ID: 0016
Revises: 0015
"""
from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('song_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('song_external_ids_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('song_external_ids_primary')),
    sa.UniqueConstraint('provider', 'external_id', name=op.f('song_external_ids_provider_external_id_unique'))
    )
    op.create_index(op.f('song_external_ids_song_id_index'), 'song_external_ids', ['song_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('song_external_ids_song_id_index'), table_name='song_external_ids')
    op.drop_table('song_external_ids')
