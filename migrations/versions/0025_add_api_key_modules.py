"""add api key modules

Revision ID: 0025
Revises: 0024
"""
from alembic import op
import sqlalchemy as sa


revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The modules a key opens; the keys made before open none until their user switches them on
    with op.batch_alter_table('api_keys') as batch_op:
        batch_op.add_column(sa.Column('modules', sa.JSON(), nullable=False, server_default='[]'))


def downgrade() -> None:
    with op.batch_alter_table('api_keys') as batch_op:
        batch_op.drop_column('modules')
