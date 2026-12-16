"""create genre_external_ids

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('genre_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('genre_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['genre_id'], ['genres.id'], name=op.f('genre_external_ids_genre_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('genre_external_ids_primary')),
    sa.UniqueConstraint('genre_id', 'provider', 'external_id', name=op.f('genre_external_ids_genre_id_provider_external_id_unique'))
    )


def downgrade() -> None:
    op.drop_table('genre_external_ids')
