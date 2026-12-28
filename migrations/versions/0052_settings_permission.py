"""the settings permission for who manages the users

Revision ID: 0052
Revises: 0051
"""
from alembic import op
import sqlalchemy as sa


revision = '0052'
down_revision = '0051'
branch_labels = None
depends_on = None

BATCH_SIZE = 500

# The settings opened with the permission of the users; now they have one of their own
USERS_PERMISSION = 'users.manage'
SETTINGS_PERMISSION = 'settings.manage'


def build_users_table() -> sa.TableClause:
    return sa.table('users',
                    sa.column('id', sa.Integer()),
                    sa.column('permissions', sa.JSON()))


def upgrade() -> None:
    # Every user that manages the users keeps the settings, in batches ordered by id
    connection = op.get_bind()
    users = build_users_table()
    last_id = 0
    while True:
        statement = sa.select(users.c.id, users.c.permissions)
        statement = statement.where(users.c.id > last_id)
        statement = statement.order_by(users.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            return
        for row in rows:
            if USERS_PERMISSION in row.permissions and SETTINGS_PERMISSION not in row.permissions:
                permissions = list(row.permissions)
                permissions.append(SETTINGS_PERMISSION)
                update = sa.update(users)
                update = update.where(users.c.id == row.id)
                update = update.values(permissions=permissions)
                connection.execute(update)
        last_id = rows[-1].id


def downgrade() -> None:
    # The permission goes away from every user that has it, in batches ordered by id: the settings open again with the
    # one of the users
    connection = op.get_bind()
    users = build_users_table()
    last_id = 0
    while True:
        statement = sa.select(users.c.id, users.c.permissions)
        statement = statement.where(users.c.id > last_id)
        statement = statement.order_by(users.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).all()
        if not rows:
            return
        for row in rows:
            if SETTINGS_PERMISSION in row.permissions:
                permissions = []
                for permission in row.permissions:
                    if permission != SETTINGS_PERMISSION:
                        permissions.append(permission)
                update = sa.update(users)
                update = update.where(users.c.id == row.id)
                update = update.values(permissions=permissions)
                connection.execute(update)
        last_id = rows[-1].id
