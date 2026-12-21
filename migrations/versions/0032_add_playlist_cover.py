"""add playlist cover

Revision ID: 0032
Revises: 0031
"""
from alembic import op
import sqlalchemy as sa


revision = '0032'
down_revision = '0031'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.add_column(sa.Column('cover', sa.String(length=1024), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.drop_column('cover')
