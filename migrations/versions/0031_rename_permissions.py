"""rename permissions

Revision ID: 0031
Revises: 0030
"""
from alembic import op
import sqlalchemy as sa


revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None

BATCH_SIZE = 500

# Each user keeps what it had, under the new name
NEW_NAMES = {
    'library.manage': 'library.edit',
    'downloads.manage': 'library.add',
    'playlists.manage': 'playlists.create',
}


def rename_permissions(names: dict[str, str]) -> None:
    # The permissions of every user, read in batches ordered by id
    connection = op.get_bind()
    table = sa.table(
        'users',
        sa.column('id', sa.Integer()),
        sa.column('permissions', sa.JSON()),
    )
    last_id = 0
    while True:
        statement = sa.select(table.c.id, table.c.permissions)
        statement = statement.where(table.c.id > last_id)
        statement = statement.order_by(table.c.id)
        statement = statement.limit(BATCH_SIZE)
        rows = connection.execute(statement).fetchall()
        if not rows:
            return
        for row in rows:
            permissions = []
            for permission in row.permissions or []:
                permissions.append(names.get(permission, permission))
            if permissions != (row.permissions or []):
                update = sa.update(table)
                update = update.where(table.c.id == row.id)
                update = update.values(permissions=permissions)
                connection.execute(update)
        last_id = rows[-1].id


def upgrade() -> None:
    rename_permissions(NEW_NAMES)


def downgrade() -> None:
    old_names = {}
    for old_name, new_name in NEW_NAMES.items():
        old_names[new_name] = old_name
    rename_permissions(old_names)
