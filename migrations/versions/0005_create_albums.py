"""create albums

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('albums',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('name_searchable', sa.String(length=255), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('cover', sa.String(length=1024), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('albums_artist_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('albums_primary'))
    )
    op.create_index(op.f('albums_artist_id_index'), 'albums', ['artist_id'], unique=False)
    op.create_index(op.f('albums_name_searchable_index'), 'albums', ['name_searchable'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('albums_name_searchable_index'), table_name='albums')
    op.drop_index(op.f('albums_artist_id_index'), table_name='albums')
    op.drop_table('albums')
