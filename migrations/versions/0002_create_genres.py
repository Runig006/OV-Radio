"""create genres

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('genres',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('name_searchable', sa.String(length=100), nullable=False),
    sa.Column('aliases', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('genres_primary')),
    sa.UniqueConstraint('name', name=op.f('genres_name_unique'))
    )
    op.create_index(op.f('genres_name_searchable_index'), 'genres', ['name_searchable'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('genres_name_searchable_index'), table_name='genres')
    op.drop_table('genres')
