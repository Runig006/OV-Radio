"""create external accounts

Revision ID: 0039
Revises: 0038
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = '0039'
down_revision = '0038'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('external_accounts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('values_encrypted', sa.Text().with_variant(mysql.MEDIUMTEXT(), 'mysql', 'mariadb'), nullable=False),
    sa.Column('status', sa.SmallInteger(), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('renew_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('external_accounts_user_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('external_accounts_primary')),
    sa.UniqueConstraint('user_id', 'name', name=op.f('external_accounts_user_id_name_unique'))
    )
    op.create_index(op.f('external_accounts_user_id_index'), 'external_accounts', ['user_id'], unique=False)
    op.create_index(op.f('external_accounts_renew_at_index'), 'external_accounts', ['renew_at'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('external_accounts_renew_at_index'), table_name='external_accounts')
    op.drop_index(op.f('external_accounts_user_id_index'), table_name='external_accounts')
    op.drop_table('external_accounts')
