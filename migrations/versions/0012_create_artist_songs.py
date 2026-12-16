"""create artist_songs

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('artist_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('is_primary', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('artist_songs_artist_id_foreign'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('artist_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('artist_songs_primary')),
    sa.UniqueConstraint('song_id', 'artist_id', name=op.f('artist_songs_song_id_artist_id_unique'))
    )
    op.create_index(op.f('artist_songs_artist_id_index'), 'artist_songs', ['artist_id'], unique=False)
    op.create_index(op.f('artist_songs_song_id_is_primary_index'), 'artist_songs', ['song_id', 'is_primary'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('artist_songs_song_id_is_primary_index'), table_name='artist_songs')
    op.drop_index(op.f('artist_songs_artist_id_index'), table_name='artist_songs')
    op.drop_table('artist_songs')
