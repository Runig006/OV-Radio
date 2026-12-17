"""delete sync interval setting

Revision ID: 0024
Revises: 0023
"""
from alembic import op
import sqlalchemy as sa


revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None

# The global interval is gone: a source without interval of its own is manual
SETTING_KEY = 'downloads.sync_interval_hours'


def upgrade() -> None:
    settings = sa.table('settings', sa.column('key', sa.String()))
    connection = op.get_bind()
    connection.execute(sa.delete(settings).where(settings.c.key == SETTING_KEY))


def downgrade() -> None:
    # Nothing to bring back: the app registers its settings when it starts
    pass
