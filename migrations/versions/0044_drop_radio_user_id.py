"""drop radio user id

Revision ID: 0044
Revises: 0043
"""
from alembic import op
import sqlalchemy as sa


revision = '0044'
down_revision = '0043'
branch_labels = None
depends_on = None

BATCH_SIZE = 500


def restore_owners() -> None:
    # Back to one owner: the first editor, or the first user when it has no editor, read in batches ordered by id
    connection = op.get_bind()
    radios = sa.table('radios', sa.column('id', sa.Integer()), sa.column('user_id', sa.Integer()))
    radio_users = sa.table('radio_users',
                           sa.column('id', sa.Integer()),
                           sa.column('radio_id', sa.Integer()),
                           sa.column('user_id', sa.Integer()),
                           sa.column('can_edit', sa.Boolean()))
    last_id = 0
    while True:
        statement = sa.select(radios.c.id)
        statement = statement.where(radios.c.id > last_id)
        statement = statement.order_by(radios.c.id)
        statement = statement.limit(BATCH_SIZE)
        radio_ids = connection.execute(statement).scalars().all()
        if not radio_ids:
            return
        for radio_id in radio_ids:
            statement = sa.select(radio_users.c.user_id)
            statement = statement.where(radio_users.c.radio_id == radio_id)
            statement = statement.order_by(radio_users.c.can_edit.desc(), radio_users.c.id)
            statement = statement.limit(1)
            user_id = connection.execute(statement).scalar()
            update = sa.update(radios)
            update = update.where(radios.c.id == radio_id)
            update = update.values(user_id=user_id)
            connection.execute(update)
        last_id = radio_ids[-1]


def upgrade() -> None:
    with op.batch_alter_table('radios') as batch_op:
        batch_op.drop_constraint(op.f('radios_user_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('radios_user_id_index'))
        batch_op.drop_column('user_id')


def downgrade() -> None:
    with op.batch_alter_table('radios') as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
    restore_owners()
    with op.batch_alter_table('radios') as batch_op:
        batch_op.alter_column('user_id', existing_type=sa.Integer(), nullable=False)
        batch_op.create_index(op.f('radios_user_id_index'), ['user_id'], unique=False)
        batch_op.create_foreign_key(op.f('radios_user_id_foreign'), 'users', ['user_id'], ['id'], ondelete='CASCADE')
