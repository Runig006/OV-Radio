"""add radio public and party token

Revision ID: 0043
Revises: 0042
"""
from alembic import op
import sqlalchemy as sa


revision = '0043'
down_revision = '0042'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The radios that were there stay private; the default only fills them and goes away
    with op.batch_alter_table('radios') as batch_op:
        batch_op.add_column(sa.Column('public', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('party_token', sa.String(length=64), nullable=True))
        batch_op.create_unique_constraint(op.f('radios_party_token_unique'), ['party_token'])
    with op.batch_alter_table('radios') as batch_op:
        batch_op.alter_column('public', existing_type=sa.Boolean(), existing_nullable=False, server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('radios') as batch_op:
        batch_op.drop_constraint(op.f('radios_party_token_unique'), type_='unique')
        batch_op.drop_column('party_token')
        batch_op.drop_column('public')
