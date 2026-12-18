"""delete musicbrainz_images module

Revision ID: 0026
Revises: 0025
"""
from alembic import op
import sqlalchemy as sa


revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None

# The module is gone: its settings and its state go with it, the covers and photos move to other modules
MODULE_NAME = 'musicbrainz_images'


def upgrade() -> None:
    settings = sa.table('settings', sa.column('key', sa.String()))
    module_states = sa.table('module_states', sa.column('name', sa.String()))
    connection = op.get_bind()
    connection.execute(sa.delete(settings).where(settings.c.key.like('musicbrainz_images.%')))
    connection.execute(sa.delete(module_states).where(module_states.c.name == MODULE_NAME))


def downgrade() -> None:
    # Nothing to bring back: the module is gone, and its settings were never kept
    pass
