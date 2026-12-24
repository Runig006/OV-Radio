"""create radio users

Revision ID: 0042
Revises: 0041
"""
from alembic import op
import sqlalchemy as sa


revision = '0042'
down_revision = '0041'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('radio_users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('radio_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('can_edit', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['radio_id'], ['radios.id'], name=op.f('radio_users_radio_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('radio_users_user_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('radio_users_primary')),
    sa.UniqueConstraint('radio_id', 'user_id', name=op.f('radio_users_radio_id_user_id_unique'))
    )
    op.create_index(op.f('radio_users_user_id_index'), 'radio_users', ['user_id'], unique=False)

    # The owner of each radio is its first editor
    radios = sa.table('radios',
                      sa.column('id', sa.Integer()),
                      sa.column('user_id', sa.Integer()),
                      sa.column('created_at', sa.DateTime()),
                      sa.column('updated_at', sa.DateTime()))
    radio_users = sa.table('radio_users',
                           sa.column('radio_id', sa.Integer()),
                           sa.column('user_id', sa.Integer()),
                           sa.column('can_edit', sa.Boolean()),
                           sa.column('created_at', sa.DateTime()),
                           sa.column('updated_at', sa.DateTime()))
    statement = sa.select(radios.c.id, radios.c.user_id, sa.true(), radios.c.created_at, radios.c.updated_at)
    insert = sa.insert(radio_users).from_select(
        ['radio_id', 'user_id', 'can_edit', 'created_at', 'updated_at'],
        statement,
    )
    op.get_bind().execute(insert)


def downgrade() -> None:
    op.drop_index(op.f('radio_users_user_id_index'), table_name='radio_users')
    op.drop_table('radio_users')
