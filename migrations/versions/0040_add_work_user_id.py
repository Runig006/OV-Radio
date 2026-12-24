"""add work user id

Revision ID: 0040
Revises: 0039
"""
from alembic import op
import sqlalchemy as sa


revision = '0040'
down_revision = '0039'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        batch_op.create_index(op.f('works_user_id_index'), ['user_id'], unique=False)
        batch_op.create_foreign_key(op.f('works_user_id_foreign'), 'users', ['user_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    with op.batch_alter_table('works') as batch_op:
        batch_op.drop_constraint(op.f('works_user_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('works_user_id_index'))
        batch_op.drop_column('user_id')
