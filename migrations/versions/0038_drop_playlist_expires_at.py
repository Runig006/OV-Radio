"""drop playlist expires_at

Revision ID: 0038
Revises: 0037
"""
from alembic import op
import sqlalchemy as sa


revision = '0038'
down_revision = '0037'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.drop_column('expires_at')


def downgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.add_column(sa.Column('expires_at', sa.DateTime(), nullable=True))
