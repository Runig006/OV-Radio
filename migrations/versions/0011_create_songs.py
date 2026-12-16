"""create songs

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('title_searchable', sa.String(length=255), nullable=False),
    sa.Column('file', sa.String(length=1024), nullable=True),
    sa.Column('md5', sa.CHAR(length=32), nullable=True),
    sa.Column('cover', sa.String(length=1024), nullable=True),
    sa.Column('file_status', sa.SmallInteger(), nullable=False),
    sa.Column('info_status', sa.SmallInteger(), nullable=False),
    sa.Column('info_hint', sa.JSON(), nullable=True),
    sa.Column('info_retry_at', sa.DateTime(), nullable=True),
    sa.Column('origin', sa.SmallInteger(), nullable=False),
    sa.Column('variant', sa.String(length=20), nullable=True),
    sa.Column('duration', sa.Integer(), nullable=True),
    sa.Column('size', sa.BigInteger(), nullable=True),
    sa.Column('bit_rate', sa.Integer(), nullable=True),
    sa.Column('sampling_rate', sa.Integer(), nullable=True),
    sa.Column('channel_count', sa.Integer(), nullable=True),
    sa.Column('replaygain_track_gain', sa.Numeric(precision=6, scale=2), nullable=True),
    sa.Column('replaygain_track_peak', sa.Numeric(precision=9, scale=6), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=True),
    sa.Column('manual_edited_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('songs_primary'))
    )
    op.create_index(op.f('songs_title_searchable_index'), 'songs', ['title_searchable'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('songs_title_searchable_index'), table_name='songs')
    op.drop_table('songs')
