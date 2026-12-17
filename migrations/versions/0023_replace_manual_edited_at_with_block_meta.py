"""replace manual edited at with block meta

Revision ID: 0023
Revises: 0022
"""
from alembic import op
import sqlalchemy as sa


revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('songs') as batch_op:
        batch_op.drop_column('manual_edited_at')
        batch_op.add_column(sa.Column('block_meta', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('songs') as batch_op:
        batch_op.alter_column('block_meta', server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('songs') as batch_op:
        batch_op.drop_column('block_meta')
        batch_op.add_column(sa.Column('manual_edited_at', sa.DateTime(), nullable=True))
