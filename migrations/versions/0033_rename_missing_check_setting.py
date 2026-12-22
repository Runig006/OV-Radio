"""rename missing check setting

Revision ID: 0033
Revises: 0032
"""
from alembic import op
import sqlalchemy as sa


revision = '0033'
down_revision = '0032'
branch_labels = None
depends_on = None

# The look for missing files is a step of the cleaner now: its interval is the one of the cleaner, with the value it had
OLD_KEY = 'files.missing_check_hours'
NEW_KEY = 'cleaner.interval_hours'


def upgrade() -> None:
    rename_setting(OLD_KEY, NEW_KEY)


def downgrade() -> None:
    rename_setting(NEW_KEY, OLD_KEY)


def rename_setting(from_key: str, to_key: str) -> None:
    settings = sa.table('settings', sa.column('key', sa.String()))
    connection = op.get_bind()
    connection.execute(sa.update(settings).where(settings.c.key == from_key).values(key=to_key))
