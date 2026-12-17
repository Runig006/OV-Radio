"""create module states

Revision ID: 0021
Revises: 0020
"""
from alembic import op
import sqlalchemy as sa


revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None

# The switches some modules kept as a setting of their own, <name>.enabled: they move to the table of the core
SWITCH_SUFFIX = '.enabled'


def upgrade() -> None:
    op.create_table('module_states',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('is_enabled', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('module_states_primary')),
    sa.UniqueConstraint('name', name=op.f('module_states_name_unique'))
    )

    settings = sa.table('settings', sa.column('id', sa.Integer()), sa.column('key', sa.String()), sa.column('value', sa.JSON()))
    module_states = sa.table('module_states', sa.column('name', sa.String()), sa.column('is_enabled', sa.Boolean()))
    connection = op.get_bind()
    rows = connection.execute(sa.select(settings).where(settings.c.key.like('%' + SWITCH_SUFFIX))).all()
    for row in rows:
        name = row.key.removesuffix(SWITCH_SUFFIX)
        # Only <name>.enabled: a deeper key is a setting of a module, not its switch
        if '.' in name:
            continue
        connection.execute(sa.insert(module_states).values(name=name, is_enabled=bool(row.value)))
        connection.execute(sa.delete(settings).where(settings.c.id == row.id))


def downgrade() -> None:
    op.drop_table('module_states')
