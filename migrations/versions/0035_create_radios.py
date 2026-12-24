"""create radios

Revision ID: 0035
Revises: 0034
"""
from alembic import op
import sqlalchemy as sa


revision = '0035'
down_revision = '0034'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('radios',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('name_searchable', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('radios_user_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('radios_primary'))
    )
    op.create_index(op.f('radios_user_id_index'), 'radios', ['user_id'], unique=False)
    op.create_index(op.f('radios_name_searchable_index'), 'radios', ['name_searchable'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('radios_name_searchable_index'), table_name='radios')
    op.drop_index(op.f('radios_user_id_index'), table_name='radios')
    op.drop_table('radios')
