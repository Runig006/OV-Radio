"""create genre_songs

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('genre_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('genre_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['genre_id'], ['genres.id'], name=op.f('genre_songs_genre_id_foreign'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('genre_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('genre_songs_primary')),
    sa.UniqueConstraint('song_id', 'genre_id', name=op.f('genre_songs_song_id_genre_id_unique'))
    )
    op.create_index(op.f('genre_songs_genre_id_index'), 'genre_songs', ['genre_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('genre_songs_genre_id_index'), table_name='genre_songs')
    op.drop_table('genre_songs')
