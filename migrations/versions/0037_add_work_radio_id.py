"""add work radio id

Revision ID: 0037
Revises: 0036
"""
from alembic import op
import sqlalchemy as sa


revision = '0037'
down_revision = '0036'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.add_column(sa.Column('radio_id', sa.Integer(), nullable=True))
        batch_op.create_index(op.f('works_radio_id_index'), ['radio_id'], unique=False)
        batch_op.create_foreign_key(op.f('works_radio_id_foreign'), 'radios', ['radio_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.drop_constraint(op.f('works_radio_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('works_radio_id_index'))
        batch_op.drop_column('radio_id')
