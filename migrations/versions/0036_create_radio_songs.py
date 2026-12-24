"""create radio_songs

Revision ID: 0036
Revises: 0035
"""
from alembic import op
import sqlalchemy as sa


revision = '0036'
down_revision = '0035'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('radio_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('radio_id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('origin', sa.SmallInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['radio_id'], ['radios.id'], name=op.f('radio_songs_radio_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('radio_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('radio_songs_primary')),
    sa.UniqueConstraint('radio_id', 'song_id', name=op.f('radio_songs_radio_id_song_id_unique'))
    )
    op.create_index(op.f('radio_songs_radio_id_sort_index'), 'radio_songs', ['radio_id', 'sort'], unique=False)
    op.create_index(op.f('radio_songs_song_id_index'), 'radio_songs', ['song_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('radio_songs_song_id_index'), table_name='radio_songs')
    op.drop_index(op.f('radio_songs_radio_id_sort_index'), table_name='radio_songs')
    op.drop_table('radio_songs')
