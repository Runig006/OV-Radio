"""create album_songs

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('album_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('album_id', sa.Integer(), nullable=False),
    sa.Column('disc', sa.Integer(), nullable=True),
    sa.Column('track', sa.Integer(), nullable=True),
    sa.Column('is_primary', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('album_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['album_id'], ['albums.id'], name=op.f('album_songs_album_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('album_songs_primary')),
    sa.UniqueConstraint('song_id', 'album_id', name=op.f('album_songs_song_id_album_id_unique'))
    )
    op.create_index(op.f('album_songs_album_id_disc_track_index'), 'album_songs', ['album_id', 'disc', 'track'], unique=False)
    op.create_index(op.f('album_songs_song_id_is_primary_index'), 'album_songs', ['song_id', 'is_primary'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('album_songs_song_id_is_primary_index'), table_name='album_songs')
    op.drop_index(op.f('album_songs_album_id_disc_track_index'), table_name='album_songs')
    op.drop_table('album_songs')
