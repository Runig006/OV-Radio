"""create playlist_songs

Revision ID: 0015
Revises: 0014
"""
from alembic import op
import sqlalchemy as sa


revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('playlist_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('playlist_id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('source_id', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['playlist_id'], ['playlists.id'], name=op.f('playlist_songs_playlist_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('playlist_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('playlist_songs_primary'))
    )
    op.create_index(op.f('playlist_songs_playlist_id_sort_index'), 'playlist_songs', ['playlist_id', 'sort'], unique=False)
    op.create_index(op.f('playlist_songs_song_id_index'), 'playlist_songs', ['song_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('playlist_songs_song_id_index'), table_name='playlist_songs')
    op.drop_index(op.f('playlist_songs_playlist_id_sort_index'), table_name='playlist_songs')
    op.drop_table('playlist_songs')
