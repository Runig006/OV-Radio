"""add radio auto discover module

Revision ID: 0047
Revises: 0046
"""
from alembic import op
import sqlalchemy as sa


revision = '0047'
down_revision = '0046'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Null on the radios there are: they discover with the default module
    with op.batch_alter_table('radios') as batch_op:
        batch_op.add_column(sa.Column('auto_discover_module', sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('radios') as batch_op:
        batch_op.drop_column('auto_discover_module')
